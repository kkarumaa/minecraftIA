# Piloter MinecraftIA avec une manageuse externe

La manageuse reçoit la demande du joueur, choisit les critères qui expriment sa réussite et les vérifie au fil des observations. Elle peut appeler le moteur directement ou demander au modèle local de choisir une action bornée. Le moteur valide l’autorisation, exécute l’action et vérifie son effet. Il compare les coordonnées et décompte les objets lui-même.

## Connexion

Depuis la racine avec Python 3.12 installé et un environnement `.venv` créé comme indiqué dans le README.

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python .\scripts\mc.py json --world qualification
& $python .\scripts\mc.py mcp --world qualification --agent-config .\reports\inference.local.json
```

Le défaut est un simulateur dont l’état du jeu est recréé à chaque lancement. Avec le même identifiant de monde et la même base de données, les observations et les résultats antérieurs restent consultables. Pour un nouvel essai du simulateur, choisissez un autre identifiant de monde. Utilisez `--telemetry <chemin>` pour lire la connexion de l’adaptateur Forge facultatif, réservé à la qualification. Le préfixe `simulation.` ou `forge.` isole les données de chaque backend. Pour Forge, choisissez un identifiant stable par monde distinct.

Le transport JSON reçoit une requête par ligne. `version` vaut 1, `op` désigne l’opération et `id` est un identifiant de transport facultatif répercuté dans la réponse. Le transport MCP stdio expose les mêmes opérations sous le préfixe `minecraftia_`. Paramétrez le client pour démarrer la commande `mcp` ci-dessus avec des chemins absolus depuis le répertoire du projet. Les sorties de protocole sont des objets JSON.

## Conduite d’une mission

1. Lisez `context` pour voir les limites de session, les capacités et leurs preuves, le profil local et le schéma des critères. Lisez `state` pour obtenir l’observation récente et l’état de suspension. `memory` renseigne les faits historiques utiles au plan.
2. Enregistrez le texte du joueur avec `mission_create`. Attribuez un `mission_id` stable. Le champ `transfer` vaut `null` pour préparer une mission libre. Le champ facultatif `night` (`"ask"`, `"sleep"` ou `"continue"`) porte la préférence de nuit du joueur pour les buts de la mission (voir **Préférence de nuit** plus bas) ; absent, le comportement reste celui d’avant.
3. Envoyez `mission_define` avec une liste de critères et `revision: 1`. Une nouvelle définition conserve l’objectif initial et le journal. Augmentez `revision` lorsque des observations imposent de réviser les critères conformément à la demande du joueur.
4. Appelez `mission_execute` pour une action liée à la mission. Copiez `session_id` et `tick` de la dernière observation sous `observation`. Pour déléguer, appelez `delegate` avec un objectif court et les critères de cette action. Utilisez `execute` pour une action indépendante.

### Sous-mission déléguée (`delegate` avec `criteria.steps`)

Ajout additif du protocole v1, format des autres opérations inchangé. `criteria` peut valoir `{"steps": [...]}` : une liste ordonnée de une à huit étapes, chacune une action (`{"name", "args"}`) ou un choix `{"any_of": [...]}` de une à huit actions. Le moteur enchaîne les étapes **dans un seul appel**, sans rendre la main à la manageuse entre deux étapes : pour chacune, l’agent local décide parmi les actions permises de l’étape (il reçoit l’objectif, `step` et `of`), le moteur prend une lecture neuve, valide par `Engine.propose` et prouve l’effet, exactement comme une délégation d’une action. Le délai entre deux lectures reste celui de l’inférence locale, ce qui garde valides la fraîcheur des observations et l’identité du coffre ouvert, là où des appels séparés de la manageuse les laissaient expirer (essai du 2026-12-14, [10.61](execution-ecran.md#1061-parcours-complet-par-une-manageuse-mcp-en-direct)).

- Chaque étape est une requête durable enregistrée sous `<request_id>#<n>` (n à partir de 1), consultable par `request_status` et citable par un critère `action_effect`. Le `request_id` de la sous-mission compte 124 caractères au plus.
- L’enchaînement s’arrête à la **première étape non confirmée** : refus (aucune entrée), abstention de l’agent local ou effet incertain. Aucune étape n’est retentée ; un effet incertain bloque toute action suivante jusqu’à `request_reconcile` sur l’étape concernée.
- Résultat : `status` (`confirmed` si toutes les étapes le sont, `uncertain` si une étape l’est, `failed` si une étape a échoué de façon prouvée (ajout additif, 2026-12-18 : bloc intact après `break_block`, `code` `action_failed`, déjà retenté par l’agent local jusqu’à `MAX_LOCAL_ATTEMPTS` = 3 essais ; l’étape porte alors `attempts` et `failed_attempts`), `in_progress` si une étape a enchaîné un ramassage (`collect`, sous-mission `<requête>+collect` à suivre par `request_status`) avant la fin du plan, sinon `refused`), `completed`, `total` et `steps` (identifiant, statut, raison, action de chaque étape tentée). Un refus avant toute entrée (capacité indisponible, attente à réconcilier) figure dans `steps` sans être enregistré.
- Rejouer le même appel relit les étapes enregistrées sans rien renvoyer ; un même `request_id` avec un autre plan est refusé avant toute action.
5. Examinez le résultat, puis relisez l’état avant de continuer. Chaque requête d’action porte un `request_id`. Après une réponse perdue, renvoyez la même requête avec le même identifiant ou consultez `request_status`.
6. Contrôlez les critères de la dernière révision avec `mission_verify`. Les contrôles renvoient `confirmed`, `unmet` ou `unavailable`. `mission_status` renvoie les opérations, la vérification enregistrée et le travail restant. Une vérification donne le résultat au moment indiqué, pour la révision indiquée.

### Sous-mission asynchrone (`delegate` avec `criteria.goal`, E8.5 lot 2)

Ajout additif du protocole v1 (JSON Lines et MCP) : les anciens critères (`any_of`, `steps`, action seule) gardent **exactement** leur comportement ; sans sous-mission en cours, toute réponse reste identique à celle d’avant. Seul le backend écran exécute des buts (`--screen`) ; ailleurs `delegate` avec `goal` est refusé (`goal_unavailable`).

**Démarrer.** `delegate` avec `criteria: {"goal": {...}}`, un but des formes de `goals.parse_goal` : `{"kind":"craft","item","quantity","source"?,"table"?}`, `{"kind":"smelt","item","quantity"?,"source","destination","furnace"?}` et, pour reprendre une cuisson, `{"kind":"smelt","resume":"<request_id>","destination","furnace"?}` (clé additive `resume`, sans `item` ni `source`). Le moteur valide le but et **répond tout de suite**, sans lecture du jeu ni entrée : `{"request_id", "mission_id", "status": "in_progress", "kind": "goal", "phase", "deadline_seconds", "next_poll_seconds", "actions_bound", "cook_seconds", "remaining_seconds", "observations": "refused_until_deadline_or_return"}`. `deadline_seconds` est calculé par le code (durées de cuisson, nombre d’actions bornées, marge), pas par la manageuse. Refus immédiats, **sans ligne ni entrée** : but invalide (`invalid_goal`), backend sans buts (`goal_unavailable`), livre de recettes absent (`no_recipe_book`, `recipes_unreadable`), autre sous-mission en cours (`sub_mission_active`), effet en attente de réconciliation. Un moment de choix ne se voit qu’en planifiant, donc après la lecture du coffre. Si l’agent local de la session sait le trancher (sorte présente dans `recommended_granularity.choice_kinds` du profil courant), le modèle local choisit et le but continue ; sinon la sous-mission se termine `blocked` / `choice_unqualified` presque aussitôt, options dans `report.evidence.choices` (voir **Choix tranchés par le modèle local** ci-dessous). Avec un agent local, `deadline_seconds` compte `choice_seconds` (30 s, clé additive de la réponse) de plus pour les appels au modèle. Rejouer le même `delegate` (même identifiant, même but) rend le suivi courant sans rien relancer. Un but `{"kind":"collect_drops","at":[x,y,z],"item"?,"quantity"?}` (ramasser les objets tombés d'un bloc, `quantity` de 1 à 64, `at` dans la zone de la session) n'exige ni livre de recettes ni four : il s'approche, attend sans entrée et prouve le gain par l'inventaire du joueur lu avant et après ; compte rendu `succeeded` / `drops_collected`, `blocked` / `drops_missing`, `drops_partial`, `inventory_full`, `out_of_zone`, `too_far`, `not_in_position`, `path_blocked` ou `uncertain` / `inventory_unproven`, jamais de nouvelle tentative (docs/monde-ramasser.md). Un but `{"kind":"find","resource","radius"?,"seconds"?}` (ajout du 2026-12-18, simulation seulement) cherche une ressource (`tree`, `stone`, `water`, un `#tag` ou un identifiant) par balayages du regard et pas d'exploration bornés, dans `min(32, rayon de la zone)` ; compte rendu `succeeded` / `found` (`evidence.found` : bloc, identifiant, distance) ou `blocked` / `not_found` avec la couverture et le motif d'arrêt (docs/deplacement.md).

**Choix tranchés par le modèle local (buts à choix, lot 2, simulation seulement).** Un but qui rencontre un moment de choix pose la question à l’agent local quand sa sorte figure dans `local_profile.recommended_granularity.choice_kinds` (mesure réelle du profil : `variant` et `sleep_or_continue` aujourd’hui, pas `fuel`). L’objectif transmis est l’`objective` du `delegate`. Le choix est un **pas borné sans entrée** (`phase: "choose"`) : le serveur ne sert aucune requête pendant l’appel, au plus `min(choice_timeout_seconds du profil, 20)` s (le premier appel charge les poids : 3 à 6 s mesurés ; le `delegate` ne précharge rien et répond tout de suite). L’option rendue est revalidée par le code, puis le but est replanifié avec elle et poursuit ; arrêt d’urgence et budget du but sont contrôlés avant et après l’appel, et le temps du choix compte dans ce budget. Chaque choix tranché figure dans `result.report.evidence.steps` (`{"name": "choice", "kind", "option", "reason", "by": "local_model" | "code", "seconds"}`) et dans la liste additive `choices_made` (de `result` pendant la sous-mission, de `report.evidence` à la fin). Ce que voit la manageuse :

- `variant` : l’option contraint la nomenclature et les fabrications (le `prefer` de chaque `craft` ne porte que cette variante) ; un choix par appel. Si le plan avec la variante choisie n’est plus réalisable : `blocked` / `chosen_variant_unrealizable` (`evidence.variants`, `missing`). Pour `fuel`, un combustible choisi hors des options couvertes donne `chosen_fuel_unavailable`.
- `sleep_or_continue` : `continue` poursuit. `sleep` arrête le but **proprement** en `blocked` / `sleep_chosen` (preuve : `evidence.choice`, `evidence.choices`), le menu ouvert étant fermé comme pour tout blocage et aucune prise ni fabrication n’ayant eu lieu : **la sous-mission ne dort pas elle-même** ; il faut faire dormir (l’action `sleep` n’est exécutable que par la session d’opérateur : `sleep` reste « non exécutable » dans le catalogue de la manageuse) puis relancer le but. Si la configuration de la session n’autorise aucun lit (`bed` absent), le code tranche `continue` sans appel au modèle (`by: "code"`, motif dans le pas).
- **Serveur : la nuit se règle avec le joueur** (`blocked` / `night_player_decision`). Quand la session sait qu'elle joue sur un serveur (`pause_stops_time: false`, mode `serveur` de l'horloge du jeu) et qu'une tâche ne finit pas avant la nuit, ni le code ni le modèle local ne tranchent (le sommeil dépend des autres joueurs, même sans lit autorisé) : le but s'arrête avant toute entrée de la phase suivante, menu fermé comme pour tout blocage (`close_on_block`). Preuve : `evidence.choices[0]` (`kind: sleep_or_continue`, `options`, `verdict`, `advice`), `evidence.mode` (`serveur`), `evidence.day` (estimation d'heure) et `evidence.day_origin` (`wake` : réveil observé ; `restored` : reprise de la mémoire du monde, à peser), `evidence.context.duree_tache_secondes`. **Conduite attendue :** demander au joueur s'il reprend la main pour la nuit, s'il dort, ou s'il veut continuer ; puis, selon sa réponse, laisser la main, faire dormir (action `sleep` d'opérateur) puis relancer, ou relancer le but en notant la consigne dans l'objectif (« Ne dors pas, continue malgré la nuit »). En solo ou mode inconnu, sans préférence de mission, rien ne change.
- **Préférence de nuit portée par la mission (`night`, ajout additif v1, 2026-12-17).** La réponse du joueur est gardée au niveau de la mission, pas du but : une relance ne repose plus la question. `night` s'accepte à `mission_create` (facultatif) et se modifie en cours de mission par `mission_plan` (`{"op":"mission_plan","mission_id":"m","night":"continue"}` ; `transfer` y devient facultatif, **au moins un** des deux est exigé, un appel qui n'envoie que `transfer` reste valide). Toute autre valeur est refusée sans effet. Le stockage est additif dans le JSON de la mission (aucune migration ; une mission d'avant, sans `night`, se lit comme « absent ») ; la valeur de création est gardée pour le rejeu de `mission_create`, qui reste accepté à l'identique, et un `mission_create` de même identifiant avec un `night` différent donne `mission_id_conflict` (champ `night` nommé). Le `delegate` lit la préférence **au moment où il est envoyé** : changer `night` n'affecte pas un but déjà lancé. Effet quand survient un moment `sleep_or_continue` (la préférence prime sur le code et le modèle, et sur le mode) : `continue` poursuit sans appel au modèle (`choices_made` : `by: "mission_preference"`, pas `by: "player"`) ; `sleep` arrête `blocked` / `sleep_chosen` (`by: "player"`) ; `ask` arrête `blocked` / `night_player_decision` **en solo comme sur serveur** (`evidence.mode` : `serveur`, `solo` ou `inconnu`) ; absent : serveur → `night_player_decision`, solo → le code ou le modèle local tranchent. **Conduite après `night_player_decision` :** demander au joueur s'il dort, continue ou reprend la main ; poser sa réponse par `mission_plan` (`night: "sleep"` ou `"continue"`, ou `"ask"` pour être de nouveau consulté) ; puis relancer le but (`sleep` : faire dormir d'abord, par l'opérateur). Le but relancé ne repose pas la question.
- **Heure lue au démarrage d'un but en solo (2026-12-18, simulation seulement).** Quand l'heure du jeu est inconnue (`evidence.day` absent ou `known: false`) et que le mode est solo, un but `craft` ou `smelt` commence par **mettre le jeu en pause environ 1 s** (Échap, lecture de `level.dat`, sortie de pause) : le monde est figé pendant ce temps, rien à faire côté manageuse. La preuve montre un pas `day_sync` dans `evidence.steps` (`status`, `code`, `paused`, `day`). Si la lecture échoue sans laisser de pause, le but continue sans heure : `evidence.day_unknown` (`status`, `code`, `reason`) dit que la nuit n'a pas pu être évaluée. Nouveau motif **`blocked` / `pause_left_open`** (`evidence.sync_status`, `sync_code`, `paused`) : la pause est peut-être restée ouverte, aucune autre entrée n'a été émise ; demander au joueur de vérifier la fenêtre (sortir de la pause) avant de relancer. Sur serveur, en mode inconnu ou si l'heure est déjà connue, aucune pause n'est faite. `mission_create` accepte `night` aussi sur le backend écran.
- Tout autre cas garde `blocked` / `choice_unqualified` avec la raison dans `evidence.choice_basis` : `no_local_agent` (aucun agent), `profile_unavailable` (profil illisible), `kind_not_qualified` (+ `unqualified_kinds`, `qualified_kinds`), `no_choice` (+ `choice_failure` : `code` `timeout`, `service_error` ou `invalid_response`, `reason`, `seconds`) ou `too_many_choices` (plus de 8 choix pour un but). Aucune option n’est jamais choisie par défaut.

**Suivre.** `request_status` d’une sous-mission en cours rend la ligne enregistrée complétée de l’état vivant dans `result` : `phase`, `actions`, `step_requests`, `announced`, `remaining_seconds`, `overdue`, `elapsed_seconds`, `job` (cuisson), puis, à la fin, `result.report` = `GoalReport.to_dict()` (`status`, `reason`, `missing`, `produced`, `actions_used`, `evidence`). Le suivi ne déclenche **aucune observation**. Appelez-le au rythme de `next_poll_seconds`.

**Annuler.** `request_cancel` (`request_id`) arrête la sous-mission **à la frontière du pas courant** : rien n’est envoyé pendant un pas ; le menu que la sous-mission avait ouvert (coffre, établi, four, inventaire) est ensuite fermé par **une seule** fermeture validée, curseur prouvé vide (`evidence.close_on_cancel`). Aucune entrée pendant un arrêt d’urgence, en vue de jeu, avec une pile portée ou un menu inconnu (`evidence.menu_left_open`). Une preuve de fermeture manquante rend `uncertain` `effect_unverified`. Réponse : la ligne terminée `cancelled` avec le compte rendu partiel (`report.reason: "cancelled"`, `evidence.open_station` si le menu est resté ouvert, `job` reprenable ; fermer le four n’arrête pas la cuisson). Idempotent sur une sous-mission déjà terminée.

**Pendant la sous-mission, aucune observation pour la manageuse.** Sont refusés **sans effet** avec le code stable `sub_mission_active` : `state`, `context`, `mission_verify`, `execute`, `mission_execute`, `mission_advance`, `request_reconcile` et un nouveau `delegate`. Le corps d’erreur porte à plat `request_id`, `phase`, `remaining_seconds`, `overdue` et `next_poll_seconds`. Restent permis, sans observation ni entrée : `request_status`, `request_cancel`, `mission_status` (clé additive `active_sub_mission` tant qu’elle tourne), `memory`, `capabilities`, `recipe`, et la préparation d’une mission (`mission_create`, `mission_plan`, `mission_define`) : la manageuse peut préparer la suite avec ce qui n’exige aucune lecture.

**À l’échéance.** Les lectures (`state`, `context`, `mission_verify`) sont rendues à la manageuse dès que `deadline_seconds` est passé **ou** que l’agent a rendu la main plus tôt (but terminé). Les **actions** de la manageuse restent refusées (`overdue: true`) tant que la sous-mission n’est pas terminée ou annulée : le but continue jusqu’à son propre budget (`min(7200, 2 × échéance + 60)` s, puis `wall_budget_exhausted`, `blocked`, cuisson reprenable) plutôt que d’être abandonné au milieu d’un menu ou d’une cuisson. Une manageuse qui préfère reprendre la main appelle `request_cancel`. Choix justifié : une action de la manageuse pendant un menu ouvert dupliquerait ou perdrait l’effet en cours (invariants 3 et 4).

**Boucle à un seul fil.** Dans les serveurs `json` et `mcp`, un fil lecteur ne fait que mettre les lignes d’entrée dans une file (il n’est lancé qu’à la première sous-mission). Le fil principal alterne **une requête servie, un pas borné** (`GoalRun.advance`) ; l’attente d’une cuisson se fait par lectures espacées d’au plus 2 s, **sans aucune entrée**. F8, le fichier d’arrêt et le premier plan sont contrôlés à chaque tour ; un arrêt termine la sous-mission `blocked` / `stopped` sans autre entrée. Aucun accès concurrent au moteur, au lecteur d’écran ni à la mémoire. La fin de l’entrée annule le but restant (`cancelled`, `reason: service_closed`), sans entrée.

**Mémoire.** La sous-mission est une ligne de la table `requests` existante (aucun changement de schéma, `user_version` inchangé, anciennes bases lues telles quelles) : état `in_progress` (but, annonce, avancement, cuisson mémorisée en heure murale), puis `succeeded`, `blocked`, `cancelled`, `unverified` ou `interrupted`. Un but dont l’effet n’est pas prouvé garde `result.status: "uncertain"` mais la colonne `unverified`, pour ne pas prendre l’emplacement unique des requêtes non résolues : c’est le pas `<request_id>#<n>` incertain qui reste à réconcilier par `request_reconcile`, comme aujourd’hui. Chaque pas du but est une requête durable `<request_id>#<n>` (preuves comprises). Au démarrage d’un serveur, toute ligne `in_progress` devient `interrupted` (motif, heure), **sans rejouer aucune entrée**. La cuisson se réconcilie par une **nouvelle sous-mission** `{"kind":"smelt","resume":"<ancien id>","destination"}` : elle rouvre le four, le relit et ne collecte que si le contenu correspond à la cuisson mémorisée (`furnace_modified` sinon, jamais de `collect` à l’aveugle).

Exemple :

```json
{"version":1,"op":"delegate","mission_id":"m","request_id":"fer1","objective":"Cuire 8 fer brut","criteria":{"goal":{"kind":"smelt","item":"raw_iron","quantity":8,"source":[102,65,100],"destination":"player"}}}
{"result":{"request_id":"fer1","status":"in_progress","phase":"start","deadline_seconds":218.0,"next_poll_seconds":15.0,"remaining_seconds":218.0,...}}
{"version":1,"op":"state"}
{"error":{"message":"Une sous-mission est en cours (fer1) : ...","code":"sub_mission_active","remaining_seconds":201.5,"overdue":false,"request_id":"fer1","phase":"open_source","next_poll_seconds":15.0}}
{"version":1,"op":"request_status","request_id":"fer1"}
{"result":{"request_id":"fer1","status":"succeeded","result":{"status":"succeeded","report":{"status":"succeeded","reason":"goal_reached","produced":[{"item":"minecraft:iron_ingot","count":8}],...}}}}
```

### Recettes : `recipe` (ajout additif v1, E8.5 lot 2)

`recipe` (`item`, `quantity` facultatif de 1 à 2304) lit le livre de recettes de la session, **sans observation ni entrée**, même pendant une sous-mission. Réponse : `{"item", "quantity", "known", "crafting": [...], "smelting": [...], "smelts_into": [...], "bill_of_materials", "observation": false}` ; chaque recette porte `id`, `kind`, `result`, `result_count` et ses ingrédients (alternatives résolues) ; `bill_of_materials` est la nomenclature descendue depuis zéro (le stock n’est pas connu) pour la quantité demandée. Refus propres : identifiant invalide, backend sans livre (`no_recipe_book`), livre illisible (`recipes_unreadable`). Exposée en MCP (`minecraftia_recipe`) comme `minecraftia_request_cancel`.

### Clé `context.observation` (backend d’observation par écran)

Quand la session s’appuie sur le backend d’observation par écran, la réponse de `context` porte en plus la clé `observation` ; elle est **absente** avec la simulation et avec Forge, dont la réponse ne change pas. Les clés existantes (`world`, `dimension`, `backend`, `permissions`, `capabilities`, `criteria_schema`, `local_profile`, `pending`) restent inchangées. `observation` décrit ce que l’écran permet aujourd’hui et se recalcule à chaque `state` :

| Champ | Contenu |
| --- | --- |
| `observed` | `false` tant qu’aucune lecture n’a eu lieu (alors `mode` vaut `observe_only` et `available` est vide) : lire `state` d’abord. |
| `mode` | `actions` si au moins une capacité est offerte, sinon `observe_only`. |
| `available`, `removed` | Capacités offertes ; capacités retirées avec `name`, `missing` (observations manquantes), `reason` (`reduced_debug_info`, `f3_closed`, `unreadable_scale`, `unknown_keys`, `unknown_format`, `unsupported_interface`, `masked`…) et `restores` (ce qui la rétablirait). |
| `profile`, `session_id`, `interface`, `problems`, `cursor_parking` | Profil du client (version, langue, échelle, motifs), session, interface lue, problèmes de la dernière lecture. |
| `menu_titles` | Titres de coffre standard acceptés, liste blanche de menus de plugin et `source` (`language`, `fallback` ou `explicit`). |
| `calibration`, `resources` | Problèmes de calibration d’icônes et de ressources du client (langue illisible : titres de repli). |

Ajout additif, sans migration : un client v1 qui ignore la clé `observation` continue de fonctionner. Les observations stockées dans la mémoire portent aussi `metadata.provenance` (`{champ: [source, confiance]}`, confiance entre 0 et 1) ; les anciens instantanés, qui n’en ont pas, restent lisibles. `mode: actions` décrit les conditions d’observation ; `available` ne dit pas que le backend exécute l’action : c’est le rôle de `execution` ci-dessous.

#### Clé `context.observation.execution` (avec `--screen`)

Avec `json --screen` ou `mcp --screen`, `observation` porte en plus la clé additive `execution` : pour chaque capacité du catalogue, si ce backend l’**exécute**, avec quel niveau de qualification, sans coordonnée ni chemin. Elle est absente quand le backend écran n’exécute rien (lecture seule : `observe`) et avec la simulation et Forge. Avec `--screen`, `--world` est obligatoire et le monde de la mémoire est préfixé `screen.` (`context.world` vaut `screen.<monde>`) ; `mission_advance` ne s’applique pas (ni `walk` ni `navigate`) : utilisez `mission_define`, `execute`/`mission_execute`/`delegate` et `mission_verify`.

```json
"execution": {
  "backend": "screen", "qualification": "screen_operator_trial",
  "suspended": null, "stack_pending": false,
  "capabilities": {
    "open": {"executable": true, "offered": true, "backend": "screen", "level": "direct",
             "reference": "docs/execution-ecran.md 10.13, 10.14", "detail": "Ouverture du coffre visé…"},
    "transfer_exact": {"executable": true, "offered": true, "backend": "screen", "level": "direct",
                       "reference": "docs/execution-ecran.md 10.16, 10.19, 10.20", "detail": "Maj + clic gardé… échelle 4."},
    "look": {"executable": false, "offered": false, "backend": "screen", "level": "none",
             "detail": "Non exécutable par ce backend : aucune entrée qualifiée pour cette capacité du catalogue."}
  }
}
```

| Champ | Contenu |
| --- | --- |
| `executable` | Vrai si ce backend a un plan d’entrées qualifié pour la capacité. Sinon `propose` la refuse avant toute entrée. |
| `offered` | Vrai si la **dernière lecture de l’écran** la permet aussi (masque d’observation). Une action exige `executable` **et** `offered`. Voir [Sens d’`offered`](#sens-doffered-documentation-2026-12-15). |
| `level` | `direct` : qualifiée dans Minecraft par le chemin du catalogue ; `simulation` : simulation seulement, ou composant qualifié en direct sans le chemin complet ; `none` : non exécutable. `reference` renvoie à la section de qualification. |
| `suspended`, `stack_pending` | Motif de suspension de l’entretien et clic de case sans preuve : tant que l’un est posé, aucune action n’est acceptée (`request_reconcile`). |

Ajout additif : aucune clé existante ne change de sens et un client v1 qui l’ignore continue de fonctionner. Les `limits` de chaque capacité (`executable`, `execution`) reflètent le backend branché.

#### Clé `context.observation.identity` (avec `--screen` et l’identification configurée)

Quand les ressources du client sont configurées (`screen.client_jar`, `resource_sources`) et qu’un lecteur d’icônes composite est actif, `observation` porte aussi la clé additive `identity`, absente sinon (avec la simulation et Forge comme avec un backend écran sans identification) : `{"sources": ["learned", "templates"], "menu": true, "identified": 12, "unidentified": 2, "unidentified_by_reason": {"unmatched": 2}, "unread": 0}`. Les nombres concernent les cases **occupées** du dernier menu lu (`menu` vaut `false` en vue de jeu, sans les quatre nombres) ; `unidentified` compte les piles dont la quantité est lue mais l’objet inconnu, avec leur motif (`ambiguous`, `conflict`, `insufficient`, `unmatched`, `unknown`), `unread` les cases non lues. Aucune coordonnée, aucun chemin, aucun nom d’objet. Une pile non identifiée ne bloque que les actions qu’elle met en cause : `transfer_exact` d’un objet identifié reste possible si aucune pile non identifiée ne peut être cet objet ; sinon la réponse de `execute` est `refused` (code `precondition`) avec une `reason` qui commence par `item_unidentified`, sans aucune entrée. Reformulez alors la mission avec des objets identifiables.

**Heure du jeu estimée : `day_clock` (ajout additif v1, 2026-12-15, simulation seulement).** Avec le backend écran, `observation` porte aussi la clé additive `day_clock`, absente sinon (simulation et Forge n'ont pas de `observation`). Elle reprend l'estimation du moteur et reste en `summary: true`. Connue : `{"known": true, "reason": "<base>", "tick": 1200, "uncertainty_ticks": 40, "night": false, "seconds_to_night": {"min": ..., "mid": ..., "max": ...}, "seconds_to_day": {...}, "night_start_ticks": {"clear": 12542, "rain": 12010}, "weather": "inconnue"}`. `night` vaut `true` (nuit certaine), `false` (certainement pas la nuit) ou `null` (peut-être). Les durées sont en secondes ; **seul `min` sert à planifier**. Inconnue : `{"known": false, "reason": "..."}` (aucun réveil observé, écran du lit, ciel en désaccord, incertitude trop grande) ; elle n'est jamais devinée. L'estimation est calculée à l'instant de l'appel : son intervalle s'élargit avec le temps écoulé sans lecture, pendant la pause et hors premier plan. La météo n'est pas lue, d'où `weather: "inconnue"` et les deux seuils de début de nuit, valeurs vanilla **à qualifier** en jeu. La clé de configuration facultative `pause_stops_time` (README) dit si le temps s'arrête en pause ; absente, la pause élargit seulement l'intervalle. Sur serveur le temps peut être modifié (commande, sommeil des autres joueurs, lag) : aucune garantie. **Origine (additif, 2026-12-17)** : `origin` vaut `wake` (compteur d'un réveil observé) ou `restored` (reprise de la dernière estimation de **ce monde** gardée dans la mémoire par un processus précédent, intervalle élargi du temps mural écoulé ; la `reason` le dit) ; une reprise trop ancienne, d'un autre mode ou après un recul de l'horloge murale donne `known: false` avec le motif. Cette heure n'ouvre aucune action ; `sleep` garde ses exigences d'observation. `sleep` ne tient aucun compte d'une base `restored`. Garanties : simulation uniquement ([détails](fabrication-cuisson.md#e84--heure-du-jeu-et-action-de-dormir-livré-en-simulation-seulement)).

### Critères vérifiables

| Type | Champs en plus de `id` et `kind` | Preuve |
| --- | --- | --- |
| `action_effect` | `request_id`, `action` avec `name` et `args` | Effet exact vérifié dans le journal de la mission. Fonctionne hors jeu. |
| `state` | `field`, `equals` | Égalité avec l’observation récente. Champs disponibles `screen`, `phase`, `target` et `open_chest`. |
| `position` | `center` avec trois coordonnées et `radius` | Distance 3D calculée depuis la position observée. |
| `inventory` | `owner`, `chest`, `item`, `min`, `max` | Compte des emplacements observés du joueur ou du coffre ouvert et identifié. `chest` vaut `null` pour `player`. `max: null` omet le maximum. Coffre **refermé**, ou inventaire du joueur illisible en vue de jeu : dernière lecture confirmée, sous conditions et jusqu’à 300 s (voir [preuve différée](#coffre-refermé--preuve-différée-ajout-additif-v1-2026-12-15)). |

Une sous-mission locale comporte une action attendue ou `{"any_of":[...]}` avec plusieurs actions candidates. Chaque option porte `name` et `args`. Le moteur recueille les observations nécessaires à la validation, fournit au modèle des lieux mémorisés avec leur provenance, puis confirme ou refuse l’action sélectionnée. L’abstention et une précondition manquante figurent dans les résultats. Utilisez le budget du profil local pour calibrer les décisions. [Profil du modèle](local-model.md)

### Constructions : carte des blocs prouvés (ajout additif v1, E12)

Conception : [vérifier une construction](monde-construire.md) (B1–B10). **Simulation seulement** à ce jour.

Le moteur tient, par monde et dimension, une **carte des blocs prouvés** (table `block_facts` de la mémoire, créée à la première écriture, `user_version` inchangée) : un fait par case (`state` `solid`/`empty`, `block` identifiant ou `null`, `proof`, `source`, `session_id`, `request_id`, `observed_unix`). Elle est alimentée par les résultats **confirmés** : pose (`place.status: placed` → `proof: placed`), cassage (`break.status: broken` → `broken`), revérification (`inspect` → `inspected`), et par le bloc visé de chaque observation en vue de jeu (`targeted`, identifiant connu seulement pour un coffre, un établi ou un four déclarés). Une pose incertaine ou un échec prouvé n'inscrit rien ; une erreur d'écriture de la carte ne change jamais le statut de l'action (clé additive `block_map_error` du résultat).

**Fraîcheur.** Un fait ne prouve que s'il vient de la session d'observation courante et a au plus `max_age_seconds` (défaut 600 s, de 1 à 3600, à qualifier) ; sinon il est seulement **remémoré** (planification) et la case est « non prouvée ».

| Type | Champs en plus de `id` et `kind` | Preuve |
| --- | --- | --- |
| `block_at` | `at`, `block` (identifiant, ou `"air"` pour une case prouvée vide) | Fait prouvé de la case. |
| `volume` | `min`, `max`, `fill` (`solid` ou `empty`), `block` facultatif (avec `solid` ; `null` = tout bloc plein) | Toutes les cases de la boîte. |
| `enclosure` | `min`, `max` (intérieur), `openings` facultatif (0 à 8 cases de la coque, tout état admis), `interior` facultatif (`any` ou `empty`) | Coque : chaque case voisine par une face de l'intérieur (murs, sol, toit) pleine ; coins et arêtes non exigés. |
| `structure` | `origin`, `blocks` (1 à 512 `{"at": [dx,dy,dz], "block"}`, décalages ≤ 32, distincts) | Chaque bloc du gabarit. |

Tous acceptent `max_age_seconds` ; au plus 4 096 cases par critère. Résultat : `confirmed` (toutes les cases prouvées conformes), `unmet` (au moins une case **prouvée** contraire), sinon `unavailable` (avec `reason`). Un bloc plein d'identifiant inconnu satisfait « plein » mais ne prouve ni ne contredit un identifiant précis. L'évidence :

```json
{"id": "abri", "status": "unavailable", "reason": "1 case(s) non prouvée(s) dans cette session …",
 "evidence": {"evidence": "block_map", "cells": 11, "proven": 10, "contrary": [], "contrary_count": 0,
              "unproven": [[101, 65, 99]], "unproven_count": 1, "remembered": 1, "recheck": [[101, 65, 99]],
              "max_age_seconds": 600, "session_id": "…"}}
```

`contrary` (≤ 32 positions), `unproven` (≤ 64, inconnues ou seulement remémorées ; `remembered` compte celles qui ont un fait seulement remémoré), `recheck` (≤ 16, les plus proches de la position lue) : cases à passer à `blocks_inspect`.

Opérations de session :

- `blocks` `{"box": {"min": [x,y,z], "max": [x,y,z]}}` (≤ 4 096 cases) : lecture de la carte, **sans observation ni entrée** ; rend `{"facts": [{"at", "state", "block", "proof", "source", "session_id", "request_id", "observed_unix", "confirmations", "contradictions", "proven"}], "summary", "session_id"}`. Servie aussi pendant une sous-mission.
- `blocks_inspect` `{"request_id", "cells": [[x,y,z], …]}` (1 à 16 cases distinctes) : pour chaque case, une requête durable `<request_id>#<n>` de la capacité interne `inspect_block` (regard seulement, aucune modification du monde) sur une lecture neuve ; arrêt au premier résultat non confirmé ; rejeu sans renvoi. Rend `{"request_id", "status", "completed", "total", "steps": [{"request_id", "status", "reason", "target", "inspect"}], "facts": [...]}`. Refusée pendant une sous-mission (`sub_mission_active`).

- `build_plan` `{"template": {"origin": [x,y,z], "blocks": [{"at": [dx,dy,dz], "block"}, …]}}` (1 à 512 blocs, décalages ≤ 32) : plan calculé par le code, **sans observation ni entrée** (servi aussi pendant une sous-mission). Rend `done` (cases déjà prouvées conformes dans cette session), `conflicts` (`[{"at", "found"}]` : autre bloc prouvé, à casser d'abord, jamais planifié), `order` (`[{"at", "block", "support", "face"}]` : couche montante puis distance à l'origine ; appui connu plein ou posé plus tôt ; bloc à gravité seulement sur un appui dessous ; `support`/`face` indicatifs, `place_block` rechoisit son appui), `unsupported` (sans appui possible : échafaudage à décider), `materials` (`needed`, `have`, `missing` ; `have`/`missing` valent `null` si l'inventaire du joueur n'est pas dans la dernière lecture, `inventory_source` dit d'où il vient), `sub_missions` (tranches d'au plus 8 poses d'un même objet : `{"objective", "item", "cells", "criteria": {"steps": [...]}}`, à envoyer telles quelles par `delegate` ; l'objet doit déjà être en main : `place_block` ne change pas de case, voir [monde-poser.md](monde-poser.md) P7) et `criterion` (critère `structure` prêt pour `mission_define`).

Exemple :

```json
{"version": 1, "op": "build_plan", "template": {"origin": [101, 64, 98], "blocks": [
  {"at": [0, 0, 0], "block": "minecraft:oak_planks"}, {"at": [0, 1, 0], "block": "minecraft:oak_planks"}]}}
{"version": 1, "op": "mission_define", "mission_id": "base", "revision": 1, "criteria": [
  {"id": "abri", "kind": "enclosure", "min": [101, 64, 98], "max": [101, 65, 98],
   "openings": [[102, 64, 98]], "interior": "empty"},
  {"id": "etabli", "kind": "block_at", "at": [100, 64, 99], "block": "minecraft:crafting_table"}]}
{"version": 1, "op": "blocks_inspect", "request_id": "verif-1", "cells": [[101, 66, 98], [100, 64, 98]]}
{"version": 1, "op": "mission_verify", "mission_id": "base", "revision": 1}
```

Consultation hors jeu : `scripts/mc.py memory --world … --backend … --blocks` (résumé) ou `--clear-blocks` (effacement de la carte du monde et de la dimension). Limites (B10) : un bloc modifié par un tiers n'est vu qu'à la revérification ; portes, lits et dalles sont `solid` ; l'orientation n'est pas lue ; un vide `inspected` ne se distingue pas d'un fluide ; en jeu, « rien visé dans la portée » n'est pas distinguable d'une ligne illisible : `inspect_block` refuse alors (`target_unreadable`) au lieu de rendre `empty` ; sur serveur avec `reducedDebugInfo`, aucune preuve par F3.

### Coffre refermé : preuve différée (ajout additif v1, 2026-12-15)

Un critère `inventory` avec `owner: "chest"` se vérifie sur le coffre **ouvert** et identifié (lecture courante, évidence inchangée). Quand le coffre est refermé, `mission_verify` s'appuie sur la **dernière lecture confirmée de ce coffre** : le résultat confirmé le plus récent, dans le même monde, la même dimension et la **même session d'observation**, dont l'observation montrait ce coffre (mêmes coordonnées) ouvert avec un contenu lisible (typiquement l'`open` ou le `transfer_exact` d'une étape). Aucune entrée n'est jamais émise pour vérifier.

La lecture ne sert que si rien n'a pu modifier le coffre depuis : aucune requête en attente, et chaque requête postérieure (de n'importe quelle mission du monde) est un refus avant entrée ou une action sans effet sur un contenu (`open`, `close`, `target`, `navigate`, `look`). Une action postérieure d'un autre type (`transfer_exact`, par exemple, même sur un autre coffre : choix prudent), un effet inconnu ou incertain, une autre session ou un coffre ouvert mais non identifié rendent le critère `unavailable` avec le motif. Un contenu non lisible (pile non identifiée) reste `unavailable`.

La preuve porte sa provenance dans `evidence` : `evidence: "last_container_reading"`, `request_id` de la requête source, `session_id`, `tick`, `read_at` (heure Unix de l'enregistrement du résultat) et `age_seconds` (et `max_age_seconds`, voir plus bas) ; `count` est le compte relevé à cette lecture. Le comptage d'un coffre ouvert est jugé sur la lecture courante : voir « Évidence des critères jugés sur la lecture courante » ci-dessous.

**Limites.** La preuve décrit l'état **à la dernière lecture**, pas l'état actuel : une modification extérieure aux requêtes du moteur (le joueur, un mécanisme du jeu, un entonnoir) n'est pas visible, et `age_seconds` permet d'en juger. La configuration ne dit pas si la session est en solo ou sur un serveur : **aucun refus automatique en mode serveur** n'est possible aujourd'hui. Sur un serveur, d'autres joueurs peuvent modifier le coffre ; la manageuse ne doit pas y tenir cette preuve pour définitive. Aucune clé de configuration n'est ajoutée ; refuser cette preuve sur un serveur supposerait que le mode soit connu (décision à prendre avec le joueur).

#### Inventaire du joueur, âge de la preuve et `last_known` (ajouts additifs v1, 2026-12-15)

**Inventaire du joueur (ajout additif v1, 2026-12-15).** Un critère `inventory` avec `owner: "player"` se juge sur la lecture courante quand `player_slots` y est lisible. En **vue de jeu**, l'inventaire est illisible : le critère est alors jugé sur la **dernière lecture confirmée où l'inventaire du joueur était lisible** (typiquement l'étape `transfer_exact` d'une sous-mission, dans un menu de coffre), du même monde, de la même dimension et de la même session. Condition **plus stricte** que pour le coffre, car l'inventaire change davantage : aucune requête en attente, et chaque requête postérieure (de n'importe quelle mission du monde) doit être **un refus avant entrée ou une action `close` confirmée**. Toute autre action (même un `target`), un effet inconnu ou incertain, une autre session rendent le critère `unavailable`. L'évidence a la même forme que pour le coffre avec `evidence: "last_player_reading"`. Cette preuve n'est tentée qu'en vue de jeu (`screen: "jeu"`) ; ailleurs, un inventaire illisible reste `unavailable`.

**Âge maximal de la preuve différée (ajout additif v1, 2026-12-15).** Le moteur garde en mémoire le dernier contenu connu, quelle que soit son ancienneté, mais ne l'affirme pas s'il est vieux. `DEFERRED_PROOF_MAX_AGE = 300` secondes (`objectives.py`, aussi dans `evidence.max_age_seconds`). Lecture différée (coffre ou joueur) qui satisfait les conditions et a **au plus** 300 s : jugée comme avant (`confirmed` ou `unmet`), avec `max_age_seconds: 300` dans l'évidence. Plus vieille : le critère reste `unavailable`, avec le motif « Lecture de N s, au-delà de 300 s : rouvrir le coffre pour vérifier. » (pour l'inventaire du joueur : « rouvrir un menu qui montre l'inventaire »), et porte la clé additive `last_known` pour planifier sans affirmer.

`last_known` : `{"counts": {objet: quantité, ...}, "request_id", "session_id", "tick", "read_at", "age_seconds", "possibly_modified": bool}` (`counts` vaut `null` si le contenu n'est pas lisible en entier). Il figure aussi quand les conditions d'invalidation ne tiennent plus (action postérieure, attente, effet inconnu) mais qu'une lecture existe : `possibly_modified` vaut alors `true` (une requête du moteur a pu changer le contenu) et la lecture n'est jamais affirmée. Il est **absent** sans lecture de la session (autre session, aucune lecture, coffre ouvert non identifié) et dans tout critère confirmé ou non atteint.

### Réponses résumées : `summary` (ajout additif v1, 2026-12-15)

`mission_status`, `request_status` et `context` acceptent le paramètre facultatif `summary` (booléen, défaut `false` ; JSON Lines et MCP, schéma d'entrée mis à jour, seul l'identifiant de `mission_status` / `request_status` reste obligatoire ; une valeur non booléenne est refusée). Sans `summary` (ou avec `false`), la réponse est **identique octet pour octet** à celle d'avant l'ajout (hormis `confirmed_transfers` et les changements de valeur et d'évidence décrits plus bas). Le paramètre résume vraiment : la première version ne retirait que `menu_slot_centers`.

**`mission_status` et `request_status` avec `summary: true`.** Chaque observation complète incluse (dans `prepared.before`, `result.observation`, et partout ailleurs où une observation complète figure) est remplacée par un **condensé** :

```json
{"screen": "coffre", "open_chest": [x, y, z] | null, "session_id": "...", "tick": 12,
 "age_seconds": 3.2, "age_basis": "request.updated_at",
 "chest_counts": {"minecraft:iron_ingot": 12} | null, "player_counts": {...} | null, "unread_slots": 1}
```

- `chest_counts` / `player_counts` : quantité par sorte d'objet tirée des cases lues ; **`null` quand le groupe n'est pas dans l'enregistrement** : illisible, absent (inventaire du joueur en vue de jeu) ou contenant des piles non identifiées (l'enregistrement public ne distingue pas ces cas). `unread_slots` n'apparaît que s'il est non nul : nombre de cases présentes mais illisibles, ignorées du compte (le compte est alors partiel).
- `age_seconds` : âge **actuel** de l'enregistrement qui porte l'observation, car une observation publiée ne porte pas son propre instant ; `age_basis` dit lequel (`request.started_at` pour `prepared.before`, `request.updated_at` pour `result.observation`). L'âge réel de l'observation est un peu supérieur. Les deux clés sont absentes si l'horodatage manque.

Ce qui **reste** pour chaque requête : `request_id`, `session_id`, `status`, `started_at`, `updated_at`, `request` (`op`, `mission_id`, `action` ou `observation` de référence, `objective`, et pour une étape déléguée `sub_mission` réduit à `{request_id, step, of}`), `prepared` réduit à `before` (condensé), `action`, `role`, `stage`, `result` (`status`, `reason`, `code`, `action`, `role`, `stage`, `observation` condensée, `local_agent` pour `request_status`), `local_agent` au premier niveau (dans `mission_status`, il n'est plus répété dans `result`). `mission_status` garde sans changement `mission`, la progression (`status`, `transfer_status`, `objectives`, compteurs), `goals` (critères et vérification, évidences comprises) et `confirmed_transfers`. Ce qui **part** : `prepared.config`, `prepared.planned` (points, deltas, touches planifiés), `prepared.before` complet (cases, `reading`, `metadata`, `provenance`, `size`, `known_stocks`), `menu_slot_centers` (`GEOMETRY_KEYS`, retiré aussi par `without_geometry`), `request.sub_mission.steps` (plan répété à chaque étape) et `request.criteria` (actions candidates) **quand l'action exécutée est connue** (elle figure déjà dans `prepared.action` et `result.action` ; une délégation refusée sans action garde ses candidates). Mesure en simulation (trois étapes `open`, `transfer_exact`, `close`, 63 centres par menu lu) : 13 727 octets sans `summary`, 4 067 avec (environ − 70 %).

**`context` avec `summary: true`.** Réduit `local_profile` à `profile`, `model`, `engine`, `hardware`, `endpoint`, `recommended_granularity` et `qualification` limitée à `{status, reason?}` (état de la mesure ; sans `evidence` : les mesures détaillées). Réduit `observation.execution.capabilities` à `{executable, level}` par capacité, car `offered`, `backend`, `reference` et `detail` recouvrent le catalogue et `observation.available` ; `backend`, `qualification`, `suspended` et `stack_pending` de `execution` restent. `capabilities`, `permissions`, `criteria_schema`, `foreground`, `pending`, `observation_error` et le reste de `observation` (dont `removed`, les motifs de retrait) restent complets. Mesure (backend écran simulé, profil local synthétique de 2,3 Ko) : 12 190 octets sans `summary`, 8 172 avec ; le profil mesuré d'un vrai modèle est plus long, l'écart y est plus grand.

### `mission_status.confirmed_transfers` (ajout additif v1, 2026-12-15)

Liste chronologique de chaque `transfer_exact` **confirmé** parmi les requêtes de la mission (`mission_advance`, `mission_execute`, étapes `<request_id>#<n>` de `delegate` ; un `execute` sans mission n'en fait pas partie) : `{"request_id", "direction": "take" | "deposit", "item", "quantity", "chest"?}`. `chest` (coordonnées) est le coffre ouvert dans l'observation qui a prouvé l'effet, absent si elle ne le donne pas. Liste vide sinon. `deposited_confirmed` et `taken_confirmed` ne changent pas pour une mission avec `transfer` (ils ne comptent que `mission_advance`) ; pour une mission sans `transfer`, ils valent `null` (voir ci-dessous) et c'est cette liste qui rend les dépôts confirmés.

### Sens d'`offered` (documentation, 2026-12-15)

`offered` (`context.observation.execution.capabilities.<nom>.offered`) dépend de la **dernière lecture de l'écran** : il dit si le masque d'observation permet la capacité à cet instant. Il vaut **faux tant qu'aucune lecture n'existe** (désormais rare : `context` lit l'écran au premier appel, voir ci-dessous) et peut changer à chaque lecture (un coffre ouvert, la nuit, la perte du premier plan). Ce n'est pas une promesse d'acceptation : `delegate` (comme `execute`) **revérifie préconditions, fraîcheur et capacités avant toute entrée** sur une lecture neuve. Une capacité `executable: true` mais `offered: false` se redemande après une nouvelle lecture (`state`).

### `context` lit l'écran au premier appel (ajout additif v1, 2026-12-15)

Quand le moteur n'a aucune lecture, ou que la dernière a plus de 1,5 s (`MAX_AGE`, l'âge maximal d'une observation), `context` fait la même lecture que `state` (lecture seule, **aucune entrée**) avant de construire sa réponse : `foreground`, `observation`, `capabilities` et `offered` sont renseignés dès le premier appel. Si la lecture échoue (`FocusLost`, fenêtre absente, état illisible), `context` **ne lève pas** : il répond normalement, `foreground` vaut `{"ok": false, "source": "refusal", ...}` pour un `focus_lost`, et la clé additive `observation_error` décrit l'échec : `{"message", "code"?}` (`code` seulement s'il est stable, p. ex. `focus_lost`). Sans échec la clé est **absente**. Avec la simulation, la réponse ne change que si aucune lecture n'existait : la lecture est alors faite (la clé `foreground` reste absente, la simulation ne publie pas le premier plan).

### Décision et durée d'inférence de l'agent local (ajout additif v1, 2026-12-15)

Pour une requête déléguée (`delegate`, y compris chaque étape `<request_id>#<n>`), le résultat enregistré porte la clé `local_agent` : `{"decision": <décision de l'agent>, "inference_seconds": <secondes mesurées autour de l'appel à l'agent>}`. `decision` est ce que l'agent a proposé (`{"kind": "action", "name", "args"}`) ou son refus (`{"kind": "no_decision", "reason"}`). La clé est conservée par `request_status`, par `request_reconcile` et dans l'entrée `steps` de la sous-mission (avec `code` quand le résultat en porte un). `mission_status` répète la valeur sur chaque élément de `requests` sous `local_agent` ; elle vaut `null` pour une requête non déléguée et pour celles enregistrées avant cet ajout (aucune migration : le JSON déjà stocké est lu tel quel).

### `mission_status` sans transfert (ajout additif v1, 2026-12-15)

Pour une mission sans `transfer` (clé absente ou `null` à la création), `transfer_status` vaut **`null`** au lieu de `in_progress`. La clé reste présente pour ne pas casser les lecteurs qui l'attendent ; `status` (critères, vérification) est inchangé. Les autres champs de progression ne concernent que les missions avec `transfer`.

**Changement de valeur approuvé par le joueur, 2026-12-15** (le seul de cette série qui ne soit pas purement additif) : pour une mission **sans** `transfer`, `taken_confirmed`, `deposited_confirmed` et `remaining` valent **`null`** (ils valaient `0`, `0` et `null`), comme `transfer_status`, partout où la progression est exposée (`mission_status`). Un `0` laissait croire à un transfert mesuré à zéro ; `null` dit « sans objet ». `objectives` reste `[]`. Avec `transfer`, rien ne change. `confirmed_transfers` reste la source du décompte des transferts confirmés d'une mission sans `transfer`.

### Évidence des critères jugés sur la lecture courante (ajout additif v1, 2026-12-15)

Tout critère jugé sur l'observation **courante** (`state`, `position`, et `inventory` jugé en direct : coffre ouvert et identifié, ou inventaire du joueur lisible) porte dans `evidence` : `evidence: "current_reading"`, `session_id`, `tick` et `age_seconds` (âge de la lecture au moment du jugement, de l'ordre de la fraction de seconde puisque `mission_verify` relit l'écran), en plus de `value`, `position`/`distance` ou `count` comme avant. C'est la même place et la même forme que l'évidence des preuves différées (`last_container_reading`, `last_player_reading`), qui garde ses propres clés (`request_id`, `read_at`, `max_age_seconds`) : la manageuse distingue ainsi une lecture actuelle d'une lecture mémorisée par la seule clé `evidence`. Un critère `action_effect` garde sa forme (`request_id`, `result_status`, `action`) et gagne `evidence: "action_effect"`, additif, pour que les quatre sortes se distinguent par la même clé ; il ne porte ni `session_id` ni `tick`, son effet venant du journal et non d'une lecture.

### Conflit d'identifiant de mission : `mission_id_conflict` (ajout additif v1, 2026-12-15)

`mission_create` avec un `mission_id` existant et un contenu **différent** échoue avec le code stable `mission_id_conflict` (JSON : `error.code` ; MCP : `isError` avec `structuredContent.error.code`). Le message nomme les champs qui diffèrent (`objective`, `transfer`, `night`), la date de création de la mission existante (UTC) et son objectif, tronqué à 80 caractères. Une recréation **à l'identique** reste acceptée et rend la mission existante, comme avant. Le code s'ajoute au tableau des codes stables ci-dessous.

### Premier plan : `context.foreground` (ajout additif v1, 2026-12-15)

`context` porte la clé `foreground` quand le backend dit si la fenêtre du client est au premier plan (backend écran et Forge) ; elle est **absente** avec la simulation. Forme : `{"ok": bool, "source": "observation" | "refusal", "age_seconds": nombre, "session_id", "tick"}` (`session_id` et `tick` seulement pour `observation`). `observation` : valeur de la dernière lecture (`ok: false` = le client n'est pas au premier plan). `refusal` : un refus `focus_lost` est plus récent que la dernière lecture, donc `ok` vaut `false` jusqu'à une nouvelle lecture réussie. L'état décrit la dernière lecture : relisez `state` pour le rafraîchir (`context` relit seul quand la dernière lecture a plus de 1,5 s). Une manageuse hébergée dans une application qui reprend le premier plan fait mettre Minecraft en pause (réglage du client) : le moteur refuse alors toute opération qui touche la fenêtre, sans entrée (essai [10.62](execution-ecran.md#1062-parcours-complet-par-une-manageuse-mcp-avec-sous-mission-déléguée)).

### Codes d'erreur stables (ajout additif v1, 2026-12-15)

Les motifs suivants portent un `code` stable, jamais remplacé par un changement de message :

| Code | Où | Sens |
| --- | --- | --- |
| `focus_lost` | Réponse de `execute`, `mission_execute`, `delegate` (`result.code`, étapes comprises) quand l'action est refusée avant entrée ; erreur de `state`, `delegate`… (JSON : `error.code` ; MCP : `isError` avec `structuredContent.error.code`) | La fenêtre du client n'est plus au premier plan. Rien n'a été envoyé. Rendre le premier plan au jeu, relire `state`, puis réessayer sous un nouvel identifiant. Un effet qui a pu se produire reste `effect_unverified`, jamais `focus_lost`. |
| `mission_id_conflict` | Erreur de `mission_create` (JSON : `error.code` ; MCP : `structuredContent.error.code`) | Identifiant de mission déjà pris par une mission au contenu différent (champs `objective`, `transfer` et/ou `night`). Rien n'est modifié ; choisir un autre identifiant ou relire la mission existante. |
| `sub_mission_active` | Erreur de `state`, `context`, `mission_verify`, `execute`, `mission_execute`, `mission_advance`, `request_reconcile`, `delegate` pendant une sous-mission asynchrone (JSON : `error.code` ; MCP : `structuredContent.error.code`) | Rien n'a été fait ni observé. Champs additionnels à plat : `request_id`, `phase`, `remaining_seconds`, `overdue`, `next_poll_seconds`. Suivre par `request_status`, annuler par `request_cancel`. |
| `invalid_goal`, `goal_unavailable`, `no_recipe_book` | Erreur de `delegate` avec `criteria.goal`, de `recipe` | But invalide, backend sans buts, livre de recettes absent. Rien n'est enregistré ni envoyé. |
| `input_lock_held` | Sortie du serveur `json --screen` / `mcp --screen` qui ne peut pas démarrer | Un autre processus garde le verrou d'entrées (le plus souvent une autre session cliente qui garde son serveur ouvert). |

Les codes déjà publiés (`stopped`, `precondition`, `effect_unverified`) ne changent pas. Une erreur de protocole sans motif stable reste `{"message": ...}`.

**`input_lock_held`.** Le serveur écrit le message en français sur l'erreur standard, une seule ligne d'erreur sur la sortie standard, puis quitte avec le code 1, sans rien envoyer ni journaliser. `json` : `{"version": 1, "error": {"code": "input_lock_held", "message": "…"}}`. `mcp` : réponse JSON-RPC sans requête en cours, `{"jsonrpc": "2.0", "id": null, "error": {"code": -32000, "message": "…", "data": {"code": "input_lock_held"}}}`. Fermez la session qui garde son serveur (ou la commande d'opérateur en cours), puis relancez.

### `cursor_empty` en vue de jeu (ajout additif v1, 2026-12-15)

Dans `state.observation`, `cursor_empty` vaut `null` (non applicable) quand `reading.screen` est `jeu` : il n'y a pas de curseur d'inventaire en vue de jeu. Dans un menu (`coffre`, `autre`…), il vaut `true` (curseur prouvé vide) ou `false` (non vide ou non prouvé). Aucune garde ne change : le moteur continue d'exiger un curseur prouvé vide dans le menu pour `transfer_exact` et `close`. Les observations déjà stockées avec `false` en vue de jeu restent lisibles.

### Qualification affichée

`context.observation.execution.capabilities.<nom>.detail` indique ce qui a été qualifié en direct : Minecraft Java 1.20.6 vanilla en solo et Forge 1.20.1 en solo, monde de qualification isolé ; aucun serveur multijoueur ni autre client n'est qualifié. Voir [10.56 à 10.62](execution-ecran.md#1056-client-moddé-forge-1201-en-direct).

### Vérification depuis l’entrée publique

Cet exemple technique utilise la configuration fictive par défaut. Il cible un coffre et vérifie la visée après l’action. Gardez le flux ouvert. La valeur de `session_id` est calculée au lancement.

```json
{"version":1,"id":1,"op":"mission_create","mission_id":"repere","objective":"Vérifier la visée du coffre source","transfer":null}
{"version":1,"id":2,"op":"mission_define","mission_id":"repere","revision":1,"criteria":[{"id":"cible","kind":"state","field":"target","equals":[102,65,100]},{"id":"action","kind":"action_effect","request_id":"viser","action":{"name":"target","args":{"target":[102,65,100]}}}]}
{"version":1,"id":3,"op":"state"}
{"version":1,"id":4,"op":"mission_execute","mission_id":"repere","request_id":"viser","action":{"name":"target","args":{"target":[102,65,100]}},"observation":{"session_id":"ID_LU","tick":1}}
{"version":1,"id":5,"op":"mission_verify","mission_id":"repere","revision":1}
```

Pour la composition déterministe des transferts, `transfer` accepte la structure de [transfer.example.json](../missions/transfer.example.json) ou un objet `{"transfers":[...]}` portant des transferts ordonnés. `mission_plan` fixe le plan d’une mission dont `transfer` est encore nul. Il fixe aussi, ou change, la préférence `night` (voir plus haut). `mission_advance` exécute au plus une action par identifiant de requête et `mission_status` décompte les quantités confirmées pour chaque transfert. Une modification extérieure de l’inventaire après prise suspend la progression. Le simulateur effectue les détours nécessaires pour dormir et attend le réveil si la nuit interrompt la mission.

## Mémoire, interruptions et reprise

```powershell
& $python .\scripts\mc.py memory --backend simulation --world qualification --kind inventory
```

`--memory` sélectionne le fichier SQLite. Le défaut est `reports/worlds.sqlite3`. La mémoire inclut la provenance, la session, le tick et l’âge du fait en secondes. `--history` montre les versions précédentes. Un inventaire aperçu sans identité de coffre est conservé dans l’observation brute. Avec `memory` par JSON ou MCP, passez `dimension` et un objet `filters` acceptant `kind`, `session_id`, `history`, `max_age` et `limit`.

Une requête persistante comprend le statut du journal et, si disponible, le résultat de l’action. `pending` signale un résultat absent. `uncertain` signale un effet vérifié comme indéterminé. `finished` signale un résultat enregistré, y compris un refus avant entrée. Un refus peut être corrigé sous un nouvel identifiant quand la précondition est satisfaite.

Si une action est indéterminée, utilisez `request_reconcile`. Le moteur relit l’effet attendu sans renvoyer d’entrée. Dans la session d’origine, il exige un tick ultérieur de la même session et conserve le blocage si une variation partielle ou un changement de connexion empêche la preuve.

**Attente laissée par un processus terminé.** Dans un nouveau processus (autre session d’observation), `request_reconcile` lève l’attente seulement si la lecture fraîche **prouve la présence de l’effet attendu** : même monde et même dimension (portée de la requête, configuration enregistrée, dimension lue), même fenêtre de jeu (titre, `pid`, `hwnd` publiés et égaux, même mode `integrated`), et vérification de l’effet par les règles de la session d’origine contre l’observation de référence persistée avec la requête (par exemple coffre attendu ouvert pour `open`, vue de jeu pour `close`, variations exactes des deux inventaires pour `transfer_exact`). Les ticks de deux sessions n’étant pas comparables, seule la fraîcheur de la lecture est exigée. Dans tous les autres cas (état inchangé ou différent, variation partielle, fenêtre ou connexion non établie, pile non identifiée, observation de référence insuffisante), la requête est refusée avec `Uncertain` et le blocage demeure : l’**absence** d’effet n’est jamais conclue depuis une autre session, car l’état observé ne distingue pas une entrée jamais émise d’un effet produit puis annulé (coffre ouvert puis fermé). Aucune entrée n’est jamais renvoyée ; une fois l’attente levée, la manageuse émet une nouvelle requête à partir d’une observation fraîche. Sans métadonnées de fenêtre (simulation), une autre session ne lève jamais l’attente. Une réinstallation du client, une session redémarrée ou une réinitialisation du simulateur peut rendre cette preuve indisponible. Traitez alors le journal et l’état de jeu observé comme des données distinctes à examiner avant toute nouvelle intervention.

**Attente abandonnée par le joueur.** Quand la preuve est définitivement indisponible (fenêtre disparue), seul le joueur peut abandonner l’attente par la commande d’opérateur `mc.py abandon` (jamais par `json` ni `mcp`, qui n’exposent aucune opération d’abandon). La manageuse le voit ainsi :

- `request_status` (et `request_reconcile`, qui la rend telle quelle) : `status: "abandoned"` et `result` avec `status: "unknown"` (l’effet n’est ni confirmé ni absent), `reason` (motif), `action`, `abandoned` (`previous_status`, `abandoned_at`, `by: "operator"`) et `previous_result`. Un `status` inconnu des anciens clients ne change aucun champ existant ; l’identifiant n’est jamais rejoué (renvoyer la même requête rend cet enregistrement sans aucune entrée).
- `mission_status` : tant qu’aucune requête n’a suivi l’abandon dans la mission, `status: "suspended"` avec `abandoned_request_id` et `suspension_reason` ; `pending_request_id` vaut `null`. Les critères `action_effect` de cette requête restent non confirmés.
- `state` et `context` : `suspended` retombe à faux et `pending` à `null`. Relisez l’état, constatez l’effet réel dans l’observation fraîche, puis émettez, si la mission l’exige encore, une **nouvelle** requête (nouvel identifiant) ; ne supposez ni que l’entrée a été émise ni qu’elle ne l’a pas été.

`stop` depuis un autre terminal demande l’arrêt. Fermez l’ancienne session et examinez l’effet éventuel de la dernière action avant `reset-stop`. Conservez ensemble la base SQLite et ses fichiers de verrouillage dans le même répertoire local. Les coordonnées et journaux doivent rester dans des emplacements ignorés.
