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
| `offered` | Vrai si la lecture courante la permet aussi (masque d’observation). Une action exige `executable` **et** `offered`. |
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
| `inventory` | `owner`, `chest`, `item`, `min`, `max` | Compte des emplacements observés du joueur ou du coffre ouvert et identifié. `chest` vaut `null` pour `player`. `max: null` omet le maximum. |

Une sous-mission locale comporte une action attendue ou `{"any_of":[...]}` avec plusieurs actions candidates. Chaque option porte `name` et `args`. Le moteur recueille les observations nécessaires à la validation, fournit au modèle des lieux mémorisés avec leur provenance, puis confirme ou refuse l’action sélectionnée. L’abstention et une précondition manquante figurent dans les résultats. Utilisez le budget du profil local pour calibrer les décisions. [Profil du modèle](local-model.md)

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
