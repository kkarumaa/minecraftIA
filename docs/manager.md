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
2. Enregistrez le texte du joueur avec `mission_create`. Attribuez un `mission_id` stable. Le champ `transfer` vaut `null` pour préparer une mission libre.
3. Envoyez `mission_define` avec une liste de critères et `revision: 1`. Une nouvelle définition conserve l’objectif initial et le journal. Augmentez `revision` lorsque des observations imposent de réviser les critères conformément à la demande du joueur.
4. Appelez `mission_execute` pour une action liée à la mission. Copiez `session_id` et `tick` de la dernière observation sous `observation`. Pour déléguer, appelez `delegate` avec un objectif court et les critères de cette action. Utilisez `execute` pour une action indépendante.

### Sous-mission déléguée (`delegate` avec `criteria.steps`)

Ajout additif du protocole v1, format des autres opérations inchangé. `criteria` peut valoir `{"steps": [...]}` : une liste ordonnée de une à huit étapes, chacune une action (`{"name", "args"}`) ou un choix `{"any_of": [...]}` de une à huit actions. Le moteur enchaîne les étapes **dans un seul appel**, sans rendre la main à la manageuse entre deux étapes : pour chacune, l’agent local décide parmi les actions permises de l’étape (il reçoit l’objectif, `step` et `of`), le moteur prend une lecture neuve, valide par `Engine.propose` et prouve l’effet, exactement comme une délégation d’une action. Le délai entre deux lectures reste celui de l’inférence locale, ce qui garde valides la fraîcheur des observations et l’identité du coffre ouvert, là où des appels séparés de la manageuse les laissaient expirer (essai du 2026-12-14, [10.61](execution-ecran.md#1061-parcours-complet-par-une-manageuse-mcp-en-direct)).

- Chaque étape est une requête durable enregistrée sous `<request_id>#<n>` (n à partir de 1), consultable par `request_status` et citable par un critère `action_effect`. Le `request_id` de la sous-mission compte 124 caractères au plus.
- L’enchaînement s’arrête à la **première étape non confirmée** : refus (aucune entrée), abstention de l’agent local ou effet incertain. Aucune étape n’est retentée ; un effet incertain bloque toute action suivante jusqu’à `request_reconcile` sur l’étape concernée.
- Résultat : `status` (`confirmed` si toutes les étapes le sont, `uncertain` si une étape l’est, sinon `refused`), `completed`, `total` et `steps` (identifiant, statut, raison, action de chaque étape tentée). Un refus avant toute entrée (capacité indisponible, attente à réconcilier) figure dans `steps` sans être enregistré.
- Rejouer le même appel relit les étapes enregistrées sans rien renvoyer ; un même `request_id` avec un autre plan est refusé avant toute action.
5. Examinez le résultat, puis relisez l’état avant de continuer. Chaque requête d’action porte un `request_id`. Après une réponse perdue, renvoyez la même requête avec le même identifiant ou consultez `request_status`.
6. Contrôlez les critères de la dernière révision avec `mission_verify`. Les contrôles renvoient `confirmed`, `unmet` ou `unavailable`. `mission_status` renvoie les opérations, la vérification enregistrée et le travail restant. Une vérification donne le résultat au moment indiqué, pour la révision indiquée.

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

### Critères vérifiables

| Type | Champs en plus de `id` et `kind` | Preuve |
| --- | --- | --- |
| `action_effect` | `request_id`, `action` avec `name` et `args` | Effet exact vérifié dans le journal de la mission. Fonctionne hors jeu. |
| `state` | `field`, `equals` | Égalité avec l’observation récente. Champs disponibles `screen`, `phase`, `target` et `open_chest`. |
| `position` | `center` avec trois coordonnées et `radius` | Distance 3D calculée depuis la position observée. |
| `inventory` | `owner`, `chest`, `item`, `min`, `max` | Compte des emplacements observés du joueur ou du coffre ouvert et identifié. `chest` vaut `null` pour `player`. `max: null` omet le maximum. Coffre **refermé**, ou inventaire du joueur illisible en vue de jeu : dernière lecture confirmée, sous conditions et jusqu’à 300 s (voir [preuve différée](#coffre-refermé--preuve-différée-ajout-additif-v1-2026-12-15)). |

Une sous-mission locale comporte une action attendue ou `{"any_of":[...]}` avec plusieurs actions candidates. Chaque option porte `name` et `args`. Le moteur recueille les observations nécessaires à la validation, fournit au modèle des lieux mémorisés avec leur provenance, puis confirme ou refuse l’action sélectionnée. L’abstention et une précondition manquante figurent dans les résultats. Utilisez le budget du profil local pour calibrer les décisions. [Profil du modèle](local-model.md)

### Coffre refermé : preuve différée (ajout additif v1, 2026-12-15)

Un critère `inventory` avec `owner: "chest"` se vérifie sur le coffre **ouvert** et identifié (lecture courante, évidence inchangée). Quand le coffre est refermé, `mission_verify` s'appuie sur la **dernière lecture confirmée de ce coffre** : le résultat confirmé le plus récent, dans le même monde, la même dimension et la **même session d'observation**, dont l'observation montrait ce coffre (mêmes coordonnées) ouvert avec un contenu lisible (typiquement l'`open` ou le `transfer_exact` d'une étape). Aucune entrée n'est jamais émise pour vérifier.

La lecture ne sert que si rien n'a pu modifier le coffre depuis : aucune requête en attente, et chaque requête postérieure (de n'importe quelle mission du monde) est un refus avant entrée ou une action sans effet sur un contenu (`open`, `close`, `target`, `navigate`, `look`). Une action postérieure d'un autre type (`transfer_exact`, par exemple, même sur un autre coffre : choix prudent), un effet inconnu ou incertain, une autre session ou un coffre ouvert mais non identifié rendent le critère `unavailable` avec le motif. Un contenu non lisible (pile non identifiée) reste `unavailable`.

La preuve porte sa provenance dans `evidence` : `evidence: "last_container_reading"`, `request_id` de la requête source, `session_id`, `tick`, `read_at` (heure Unix de l'enregistrement du résultat) et `age_seconds` (et `max_age_seconds`, voir plus bas) ; `count` est le compte relevé à cette lecture. Le comptage d'un coffre ouvert garde la forme d'avant (sans `evidence`, avec `session_id` et `tick` de l'observation courante).

**Limites.** La preuve décrit l'état **à la dernière lecture**, pas l'état actuel : une modification extérieure aux requêtes du moteur (le joueur, un mécanisme du jeu, un entonnoir) n'est pas visible, et `age_seconds` permet d'en juger. La configuration ne dit pas si la session est en solo ou sur un serveur : **aucun refus automatique en mode serveur** n'est possible aujourd'hui. Sur un serveur, d'autres joueurs peuvent modifier le coffre ; la manageuse ne doit pas y tenir cette preuve pour définitive. Aucune clé de configuration n'est ajoutée ; refuser cette preuve sur un serveur supposerait que le mode soit connu (décision à prendre avec le joueur).

#### Inventaire du joueur, âge de la preuve et `last_known` (ajouts additifs v1, 2026-12-15)

**Inventaire du joueur (ajout additif v1, 2026-12-15).** Un critère `inventory` avec `owner: "player"` se juge sur la lecture courante quand `player_slots` y est lisible. En **vue de jeu**, l'inventaire est illisible : le critère est alors jugé sur la **dernière lecture confirmée où l'inventaire du joueur était lisible** (typiquement l'étape `transfer_exact` d'une sous-mission, dans un menu de coffre), du même monde, de la même dimension et de la même session. Condition **plus stricte** que pour le coffre, car l'inventaire change davantage : aucune requête en attente, et chaque requête postérieure (de n'importe quelle mission du monde) doit être **un refus avant entrée ou une action `close` confirmée**. Toute autre action (même un `target`), un effet inconnu ou incertain, une autre session rendent le critère `unavailable`. L'évidence a la même forme que pour le coffre avec `evidence: "last_player_reading"`. Cette preuve n'est tentée qu'en vue de jeu (`screen: "jeu"`) ; ailleurs, un inventaire illisible reste `unavailable`.

**Âge maximal de la preuve différée (ajout additif v1, 2026-12-15).** Le moteur garde en mémoire le dernier contenu connu, quelle que soit son ancienneté, mais ne l'affirme pas s'il est vieux. `DEFERRED_PROOF_MAX_AGE = 300` secondes (`objectives.py`, aussi dans `evidence.max_age_seconds`). Lecture différée (coffre ou joueur) qui satisfait les conditions et a **au plus** 300 s : jugée comme avant (`confirmed` ou `unmet`), avec `max_age_seconds: 300` dans l'évidence. Plus vieille : le critère reste `unavailable`, avec le motif « Lecture de N s, au-delà de 300 s : rouvrir le coffre pour vérifier. » (pour l'inventaire du joueur : « rouvrir un menu qui montre l'inventaire »), et porte la clé additive `last_known` pour planifier sans affirmer.

`last_known` : `{"counts": {objet: quantité, ...}, "request_id", "session_id", "tick", "read_at", "age_seconds", "possibly_modified": bool}` (`counts` vaut `null` si le contenu n'est pas lisible en entier). Il figure aussi quand les conditions d'invalidation ne tiennent plus (action postérieure, attente, effet inconnu) mais qu'une lecture existe : `possibly_modified` vaut alors `true` (une requête du moteur a pu changer le contenu) et la lecture n'est jamais affirmée. Il est **absent** sans lecture de la session (autre session, aucune lecture, coffre ouvert non identifié) et dans tout critère confirmé ou non atteint.

### Réponses résumées : `summary` (ajout additif v1, 2026-12-15)

`mission_status` et `request_status` acceptent le paramètre facultatif `summary` (booléen, défaut `false` ; JSON Lines et MCP, schéma d'entrée mis à jour, seul l'identifiant reste obligatoire ; une valeur non booléenne est refusée). Avec `summary: true`, les observations incluses (avant et après de chaque requête, résultats, évidences) perdent la **géométrie d'écran** : la clé `menu_slot_centers` (centres des cases du menu, une liste de points par observation). Aucune autre donnée n'est retirée : les cases, comptes, positions, `size`, `provenance` et les points d'entrée planifiés restent. Sans `summary` (ou avec `false`), la réponse est **identique octet pour octet** à celle d'avant l'ajout, hormis la clé `confirmed_transfers` ci-dessous. Mesure en simulation (trois étapes `open`, `transfer_exact`, `close`, 63 centres par menu lu) : 13 720 octets sans `summary`, 10 562 avec (environ − 23 %) ; l'écart croît avec le nombre d'étapes.

### `mission_status.confirmed_transfers` (ajout additif v1, 2026-12-15)

Liste chronologique de chaque `transfer_exact` **confirmé** parmi les requêtes de la mission (`mission_advance`, `mission_execute`, étapes `<request_id>#<n>` de `delegate` ; un `execute` sans mission n'en fait pas partie) : `{"request_id", "direction": "take" | "deposit", "item", "quantity", "chest"?}`. `chest` (coordonnées) est le coffre ouvert dans l'observation qui a prouvé l'effet, absent si elle ne le donne pas. Liste vide sinon. `deposited_confirmed` et `taken_confirmed` ne changent pas (ils ne comptent que `mission_advance`) : pour une mission sans `transfer`, c'est cette liste qui rend les dépôts confirmés.

### Sens d'`offered` (documentation, 2026-12-15)

`offered` (`context.observation.execution.capabilities.<nom>.offered`) dépend de la **dernière lecture de l'écran** : il dit si le masque d'observation permet la capacité à cet instant. Il vaut **faux tant qu'aucune lecture n'existe** (désormais rare : `context` lit l'écran au premier appel, voir ci-dessous) et peut changer à chaque lecture (un coffre ouvert, la nuit, la perte du premier plan). Ce n'est pas une promesse d'acceptation : `delegate` (comme `execute`) **revérifie préconditions, fraîcheur et capacités avant toute entrée** sur une lecture neuve. Une capacité `executable: true` mais `offered: false` se redemande après une nouvelle lecture (`state`).

### `context` lit l'écran au premier appel (ajout additif v1, 2026-12-15)

Quand le moteur n'a aucune lecture, ou que la dernière a plus de 1,5 s (`MAX_AGE`, l'âge maximal d'une observation), `context` fait la même lecture que `state` (lecture seule, **aucune entrée**) avant de construire sa réponse : `foreground`, `observation`, `capabilities` et `offered` sont renseignés dès le premier appel. Si la lecture échoue (`FocusLost`, fenêtre absente, état illisible), `context` **ne lève pas** : il répond normalement, `foreground` vaut `{"ok": false, "source": "refusal", ...}` pour un `focus_lost`, et la clé additive `observation_error` décrit l'échec : `{"message", "code"?}` (`code` seulement s'il est stable, p. ex. `focus_lost`). Sans échec la clé est **absente**. Avec la simulation, la réponse ne change que si aucune lecture n'existait : la lecture est alors faite (la clé `foreground` reste absente, la simulation ne publie pas le premier plan).

### Décision et durée d'inférence de l'agent local (ajout additif v1, 2026-12-15)

Pour une requête déléguée (`delegate`, y compris chaque étape `<request_id>#<n>`), le résultat enregistré porte la clé `local_agent` : `{"decision": <décision de l'agent>, "inference_seconds": <secondes mesurées autour de l'appel à l'agent>}`. `decision` est ce que l'agent a proposé (`{"kind": "action", "name", "args"}`) ou son refus (`{"kind": "no_decision", "reason"}`). La clé est conservée par `request_status`, par `request_reconcile` et dans l'entrée `steps` de la sous-mission (avec `code` quand le résultat en porte un). `mission_status` répète la valeur sur chaque élément de `requests` sous `local_agent` ; elle vaut `null` pour une requête non déléguée et pour celles enregistrées avant cet ajout (aucune migration : le JSON déjà stocké est lu tel quel).

### `mission_status` sans transfert (ajout additif v1, 2026-12-15)

Pour une mission sans `transfer` (clé absente ou `null` à la création), `transfer_status` vaut **`null`** au lieu de `in_progress`. La clé reste présente pour ne pas casser les lecteurs qui l'attendent ; `status` (critères, vérification) est inchangé. Les autres champs de progression (`taken_confirmed`, `deposited_confirmed`, `objectives`) ne concernent que les missions avec `transfer`.

### Premier plan : `context.foreground` (ajout additif v1, 2026-12-15)

`context` porte la clé `foreground` quand le backend dit si la fenêtre du client est au premier plan (backend écran et Forge) ; elle est **absente** avec la simulation. Forme : `{"ok": bool, "source": "observation" | "refusal", "age_seconds": nombre, "session_id", "tick"}` (`session_id` et `tick` seulement pour `observation`). `observation` : valeur de la dernière lecture (`ok: false` = le client n'est pas au premier plan). `refusal` : un refus `focus_lost` est plus récent que la dernière lecture, donc `ok` vaut `false` jusqu'à une nouvelle lecture réussie. L'état décrit la dernière lecture : relisez `state` pour le rafraîchir (`context` relit seul quand la dernière lecture a plus de 1,5 s). Une manageuse hébergée dans une application qui reprend le premier plan fait mettre Minecraft en pause (réglage du client) : le moteur refuse alors toute opération qui touche la fenêtre, sans entrée (essai [10.62](execution-ecran.md#1062-parcours-complet-par-une-manageuse-mcp-avec-sous-mission-déléguée)).

### Codes d'erreur stables (ajout additif v1, 2026-12-15)

Les motifs suivants portent un `code` stable, jamais remplacé par un changement de message :

| Code | Où | Sens |
| --- | --- | --- |
| `focus_lost` | Réponse de `execute`, `mission_execute`, `delegate` (`result.code`, étapes comprises) quand l'action est refusée avant entrée ; erreur de `state`, `delegate`… (JSON : `error.code` ; MCP : `isError` avec `structuredContent.error.code`) | La fenêtre du client n'est plus au premier plan. Rien n'a été envoyé. Rendre le premier plan au jeu, relire `state`, puis réessayer sous un nouvel identifiant. Un effet qui a pu se produire reste `effect_unverified`, jamais `focus_lost`. |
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

Pour la composition déterministe des transferts, `transfer` accepte la structure de [transfer.example.json](../missions/transfer.example.json) ou un objet `{"transfers":[...]}` portant des transferts ordonnés. `mission_plan` fixe le plan d’une mission dont `transfer` est encore nul. `mission_advance` exécute au plus une action par identifiant de requête et `mission_status` décompte les quantités confirmées pour chaque transfert. Une modification extérieure de l’inventaire après prise suspend la progression. Le simulateur effectue les détours nécessaires pour dormir et attend le réveil si la nuit interrompt la mission.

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
