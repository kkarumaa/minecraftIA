# MinecraftIA

Moteur de missions généraliste pour **Minecraft Java sous Windows**. Le joueur confie une mission en langage naturel à une **IA manageuse externe** (via JSON ou MCP). Elle la traduit en critères vérifiables, consulte les capacités, les autorisations de la session, le profil du modèle local, la mémoire du monde et l’état courant, puis pilote le moteur ou délègue des sous-missions bornées à un **agent local** jusqu’à l’accomplissement vérifié ou à un blocage identifié.

**Objectif : fonctionner sur n’importe quel client Minecraft Java**, vanilla ou moddé, en solo comme sur un serveur, sans mod, plugin, commande de triche ni droit d’opérateur. L’observation repose sur ce que le client affiche et l’exécution sur les entrées clavier et souris de Windows. Les règles de travail des agents (Codex, Claude Code…) sont dans [AGENTS.md](AGENTS.md). L’avancement du développement, les prochaines étapes et l’historique des sessions sont tenus dans [docs/pilotage](docs/pilotage/etat.md).

- [Connexion de la manageuse, suivi des missions et reprise](docs/manager.md)
- [Installation et mesure du modèle local](docs/local-model.md)
- [Contrôle et qualification Windows](docs/control-windows.md)
- [Adaptateur Forge facultatif](docs/forge-telemetry.md), hérité de la première version

## État de livraison

| Composant | État |
| --- | --- |
| Moteur, validation des actions, missions et reprise (JSON/MCP v1) | Livré et testé en simulation. |
| Mémoire du monde SQLite | Livrée, interrogeable hors jeu. |
| Installation et profil du modèle local (Ollama) | Livrés, mesurés avec des poids réels sur la mission simulée. |
| Observation et exécution sans mod (capture, lecture de l’écran, `SendInput`) | Partielle : capture et entrées Win32 disponibles ; lecture automatique de l’écran codée et testée en simulation, accessible en **lecture seule** par `scripts/mc.py observe` (aucune action en jeu par ce chemin tant que l’exécution n’est pas branchée). Lecture de l’état encore assistée par un opérateur pour les sessions d’action. À qualifier sur client vanilla, moddé et serveur. |
| Adaptateur Forge (`--telemetry`) | Facultatif, lié à Direwolf20 1.20.1. Ne doit pas devenir une condition d’une capacité. |

Les qualifications en jeu se font dans l’instance **vanilla** de l’application FTB, sur le monde figé `MinecraftIA-Qualification` (Paisible), restauré avant chaque essai : [monde de qualification](docs/monde-qualification.md). Les mondes existants ne sont jamais modifiés sans autorisation explicite.

## Mission simulée

Lancez les démonstrations depuis la racine avec Python 3.12 dans `.venv`.

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python .\scripts\mc.py demo
foreach ($scenario in 'insufficient', 'night', 'stopped', 'uncertain') {
    & $python .\scripts\mc.py demo --scenario $scenario
}
```

Le fichier [de mission](missions/transfer.example.json) désigne les deux coffres fictifs, l’identifiant de l’objet et la quantité exacte. Utilisez `--mission` pour donner un autre fichier et `--config` pour configurer sa zone. Le résultat détaille les sous-objectifs, chaque action et les quantités confirmées.

| Scénario | Résultat simulé |
| --- | --- |
| `normal` | 5 lingots transférés. Le coffre source passe de 12 à 7 et la destination de 1 à 6. |
| `insufficient` | 2 lingots disponibles pour 5 demandés. Aucun transfert. |
| `night` | 5 lingots pris, aucun dépôt. Le coffre est fermé et la mission se met en pause après confirmation du coucher. |
| `stopped` | Arrêt avant la première action. |
| `uncertain` | Seulement 4 des 5 lingots demandés changent d’inventaire. Le moteur suspend les actions et confirme 0 transfert exact. |

Une mission interrompue avec des effets partiels ou incertains conserve son avancement dans le processus. Un nouvel appel avec le même objectif est alors refusé. Pour traiter un reliquat, réconciliez d’abord l’action en attente et lisez les stocks et les quantités déjà confirmées. La simulation repart avec une nouvelle session et des stocks fictifs réinitialisés à chaque lancement.

## Interface JSON v1

Ajoutez `--world <nom>` à `json` ou `mcp` pour ouvrir une session persistante. Les opérations `context`, `mission_create`, `mission_define`, `mission_status` et `mission_verify` y structurent les missions (`context` lit l’écran, sans aucune entrée, quand il n’a pas de lecture récente ; `context`, `mission_status` et `request_status` acceptent `summary: true` pour des réponses résumées ; une mission sans `transfer` publie des compteurs `null`). Le mode historique ci-dessous reste disponible quand `--world` est omis. [Protocole des missions](docs/manager.md)

```powershell
@(
  '{"version":1,"id":1,"op":"capabilities"}'
  '{"version":1,"id":2,"op":"state"}'
) | & $python .\scripts\mc.py json
```

Gardez le même processus ouvert pendant une session. Écrivez un objet JSON UTF-8 par ligne sur l’entrée standard. Chaque réponse porte `version`, l’`id` fourni le cas échéant et un champ `result` ou `error`. L’IA externe peut découper une demande en objectifs, appeler directement le moteur ou déléguer une décision à un agent local.

| Opération | Champs en plus de `version` et `op` | Résultat |
| --- | --- | --- |
| `capabilities` | | Noms actifs et schéma JSON de leurs paramètres. |
| `state` | | Dernière observation et indicateur de suspension. |
| `propose` | `name`, `args`, `observation` | Validation et exécution d’une seule action. |
| `reconcile` | | Nouvelle vérification de l’effet en attente. Aucun envoi d’entrée. |
| `mission` | `mission` | Parcours déterministe des deux coffres avec résultats intermédiaires. |
| `decide` | `objective` | Suggestion structurée de l’agent local ou motif d’abstention. |
| `step` | `objective` | Décision locale suivie, si possible, d’une seule action validée. |

Pour `propose`, copiez uniquement `session_id` et `tick` de la dernière observation dans `observation`. Remplacez `ID_LU` et le tick dans cet exemple.

```json
{"version":1,"id":3,"op":"propose","name":"target","args":{"target":[102,65,100]},"observation":{"session_id":"ID_LU","tick":1}}
```

`refused` signifie que l’action n’a pas été envoyée. `confirmed` renvoie une observation ultérieure qui prouve l’effet attendu. `uncertain` peut correspondre à un effet partiel et suspend tout nouvel envoi. `reconcile` lève la suspension uniquement si l’effet attendu devient observable. Actualisez l’état avant de proposer si le contexte a changé ou si la lecture a expiré. `stop` depuis un autre terminal demande l’arrêt avant la prochaine action.

La simulation expose `navigate`, `target`, `open`, `close`, `sleep` et `transfer_exact`. Chaque pas simulé est horizontal, inférieur à un bloc, soumis à la marge de mouvement et vérifié par la position suivante. La nuit, le déplacement et la visée prioritaires sont ceux du lit. Le transfert exige un coffre autorisé identifié, un curseur vide, le stock et la place nécessaires. Il confirme les variations exactes de l’objet dans les deux inventaires. Se reporter aux [conditions des capacités de collecte](docs/control-windows.md#capacités-de-collecte) pour la fabrication et la cuisson.

### MCP sur les flux standard

Configurez le client pour démarrer `<chemin absolu vers .venv\Scripts\python.exe> <chemin absolu vers scripts\mc.py> mcp`. Les options de simulation, de télémétrie et d’inférence sont les mêmes qu’avec `json`. Avec `--world`, les outils de mission et de mémoire sont disponibles via MCP. L’adaptateur utilise le dialogue d’initialisation et le transport stdio de la version MCP `2025-11-25`. [Spécification des outils MCP](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

### Agent local Ollama

Lancez `& $python .\scripts\mc.py setup-local` pour inspecter les ressources et obtenir une recommandation. Ajoutez `--confirm` et éventuellement `--profile <nom>` pour mesurer le modèle choisi et enregistrer le profil. [Installation et interprétation des mesures](docs/local-model.md)

```powershell
'{"version":1,"op":"decide","objective":"Viser le coffre source [102,65,100]"}' |
    & $python .\scripts\mc.py json --agent-config .\config.inference.example.json
```

Le [fichier de profils](config.inference.example.json) est indépendant de la configuration du monde. Sans option `--profile`, cet exemple sélectionne `gpu-standard`. Pour choisir un autre profil, ajoutez `--profile` et son nom. Le tag sélectionné doit figurer dans `ollama list`. `ollama ps` permet de relever le placement CPU/GPU effectif. Les poids restent dans le stockage d’Ollama.

| Profil | Modèle Ollama | Contexte |
| --- | --- | ---: |
| `cpu` | `qwen2.5:1.5b` | 4 096 jetons |
| `gpu-limite` | `qwen3.5:4b` | 4 096 jetons |
| `gpu-standard` | `qwen3.5:9b` | 4 096 jetons |
| `gpu-plus` | `gemma4:12b` | 8 192 jetons |

Le modèle reçoit un objectif borné, l’état et le catalogue actif. Les profils GPU envoient `think: false` pour demander une réponse structurée courte. Après l’inférence, le moteur reprend une observation et valide la décision si le contexte est resté stable. Les tests unitaires utilisent un serveur HTTP simulant Ollama. La commande `setup-local --confirm` mesure les poids installés et la commande `benchmark` évalue la composition des actions en simulation. [API Ollama](https://docs.ollama.com/api/chat) · [Sorties structurées Ollama](https://docs.ollama.com/capabilities/structured-outputs)

## Installation et observation passive

Depuis la racine du projet, en PowerShell :

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python --version
& $python .\scripts\mc.py status
& $python .\scripts\mc.py capture --hwnd $hwnd --capture .\captures\etat.png --wait 5
```

Utilisez Python 3.12. Si nécessaire, créez l’environnement avec `py -3.12 -m venv .venv` ou avec le chemin de votre installation Python. Installez les dépendances d’exécution avec `& $python -m pip install -r requirements.txt` (numpy, utilisé par la lecture de l’écran du backend d’observation) ; la bibliothèque standard suffit pour la capture GDI et l’encodage PNG. Pour développer, installez aussi les outils de vérification (Ruff, linter) avec `& $python -m pip install -r requirements-dev.txt`.

La fenêtre du jeu est détectée **sans dépendre de son titre** : fenêtre visible de premier niveau, processus Java (`javaw.exe` ou `java.exe`) et classe de fenêtre `GLFW30` (clients LWJGL3 récents). Priorité : `--hwnd` explicite, puis critères de la clé facultative `window` de la configuration (`--config`, acceptée par `status` et `capture`), puis critères par défaut. `status` liste les fenêtres correspondantes (`games`), celles dont l’exécutable est inaccessible (`unverifiable`, jamais choisies automatiquement) et les fenêtres proches rejetées. S’il y a zéro ou plusieurs correspondances, la commande échoue en listant les candidats (hwnd, pid, processus, classe, titre) sans en choisir un : relevez alors le `hwnd` voulu dans `status` et passez `--hwnd`, ou précisez `window`. Pour un client d’une autre classe ou d’un autre processus (ou pour départager plusieurs instances), ajoutez à la configuration :

```json
"window": {"processes": ["javaw.exe", "java.exe"], "classes": ["GLFW30"], "title_pattern": "^Mon modpack"}
```

Les trois champs sont facultatifs ; sans la clé `window`, les valeurs par défaut ci-dessus s’appliquent et les configurations existantes restent valides. `title_pattern` (expression régulière, recherche partielle) est un critère complémentaire, jamais requis. Un `--hwnd` explicite doit désigner une fenêtre visible de premier niveau mais n’est pas recoupé avec les critères : à vous de le vérifier. `capture` attend cinq secondes par défaut pour vous laisser passer au jeu. Cette commande reste disponible après un arrêt et n’envoie aucune entrée. Utilisez un client en mode fenêtré, entièrement visible, sans superposition ni changement de résolution pendant les actions.

## Observer l’écran (lecture seule)

`observe` lit l’écran du jeu sans aucun mod, commande ni droit d’opérateur et **n’envoie aucune entrée clavier ou souris** : il capture la fenêtre choisie, lit F3, l’interface ouverte et les cases visibles, puis affiche en JSON le rapport d’observation, le verdict du moteur, le masque des capacités (offertes ou retirées, avec le motif et ce qui les rétablit) et le contexte. Les fichiers du client (`options.txt`, police, langue) sont lus, jamais écrits. Placez le jeu au premier plan pendant `--wait` secondes (5 par défaut, comme `capture`) ; la fenêtre est choisie comme pour `status` (`--hwnd`, clé `window`, défauts).

```powershell
& $python .\scripts\mc.py observe --config .\config.local.json --hwnd $hwnd --wait 5
```

La configuration (`--config`) porte la clé facultative **`screen`**. Elle s’ajoute à `window` sans modifier les configurations existantes, qui restent valides (sans `screen`, seule la commande `observe` la réclame). Tous ses champs sont facultatifs et inconnus tant qu’ils ne sont pas fournis (jamais supposés) ; les clés inconnues sont refusées. Exemple avec des valeurs **fictives** :

```json
"screen": {
  "instance_dir": "C:/Chemin/Fictif/instance",
  "version": "1.20.6", "loader": "vanilla",
  "font_path": "C:/Chemin/Fictif/client.jar", "font_member": "assets/minecraft/textures/font/ascii.png",
  "assets_dir": "C:/Chemin/Fictif/assets", "assets_index": "17",
  "client_jar": "C:/Chemin/Fictif/client.jar",
  "resource_sources": ["C:/Chemin/Fictif/mon-pack.zip"],
  "identity": {"mode": "auto", "tolerance": 3},
  "plugin_titles": ["Boutique du serveur"]
}
```

| Champ | Rôle |
| --- | --- |
| `instance_dir` | Dossier d’instance contenant `options.txt` (ou un sous-dossier `.minecraft` ou `minecraft`) : raccourcis, échelle d’interface, langue, `reducedDebugInfo`. Absent ou illisible : motif `unknown_keys`, observation seule. Requis par `observe`. |
| `version`, `loader` | Version et chargeur déclarés, car `options.txt` ne les contient pas. Sans `version` : motif `unknown_format` et pas de lecture de F3. |
| `font_path`, `font_member` | Feuille de glyphes `ascii.png` du client (fichier, ou entrée `font_member` d’une archive : jar, pack de ressources). Requise pour lire le texte. |
| `lang_path`, `lang_member` ou `assets_dir`, `assets_index` | Fichier de langue du client (fichier ou entrée d’archive), ou dossier d’actifs du lanceur d’où la langue de `options.txt` est lue. Les titres de coffre (`container.chest`, `container.chestDouble`) en sont dérivés. |
| `plugin_titles` | Liste blanche de titres de menus de plugin (au plus 64). Un titre listé n’est accepté que si la géométrie est celle d’un conteneur standard ; tout autre menu inconnu est refusé. |
| `client_jar` | Jar du client (textures et modèles d’objets), lu **en lecture seule** pour identifier les objets plats par gabarits (voir ci-dessous). Facultatif : absent, le lecteur d’icônes reste celui de la calibration locale, exactement comme avant. |
| `resource_sources` | Liste de jars, zips ou dossiers de packs ou de mods (au plus 16), par **priorité décroissante** : le premier qui fournit un fichier l’emporte, `client_jar` vient toujours en dernier. Un pack listé dans `options.txt` mais absent ici n’est pas pris en compte (les objets qu’il redessine restent inconnus, avec un problème `identity.packs`). |
| `identity` | Réglages de l’identification, tous facultatifs : `mode` (`auto` par défaut, `templates`, `hover`, `off` ; seuls `auto` et `templates` activent les gabarits, `hover` et `off` les désactivent), `tolerance` (entier de 0 à 32, écart maximal par canal et par pixel, 3 par défaut), `confirm_by_tooltip` (`mutating` par défaut : avant un `transfer_exact` dont la pile source n’est identifiée que par gabarits, l’infobulle est lue sur la trame survolée du passage unique du pointeur qui précède le clic (le pointeur va une fois sur la case et y reste jusqu’à l’appui ; une infobulle pas encore affichée est attendue sans bouger le pointeur, au plus 0,5 s et 6 trames) et son nom doit être celui du fichier de langue pour cet objet, sinon refus avant tout clic et regarage du pointeur ; `ambiguous` : seulement quand plusieurs gabarits correspondaient ; `never` : aucune confirmation), `max_hover_per_read` (0 à 16, 4 par défaut : survols d’apprentissage au plus par appel, 0 désactive l’apprentissage) et `max_hover_per_mission` (0 à 64, 12 par défaut, clé additive : survols d’apprentissage au plus **par mission** ; 0 désactive l’apprentissage automatique en mission ; budget aussi appliqué à la commande `learn` de la session opérateur). Les deux sont **actives** : la confirmation exige un fichier de langue lisible (`lang_path` ou `assets_dir`) et une infobulle vanilla dont le cadre est complet et unique (une ou plusieurs lignes, cadre pouvant passer au-dessus de cases occupées) : seul le nom de la première ligne est lu, en entier, dans une seule des couleurs de formatage vanilla (blanc, jaune, aqua, violet clair, etc.) avec son ombre exacte, les lignes suivantes étant ignorées ; un nom illisible, absent de la langue, partagé par plusieurs objets ou différent refuse le transfert avec le motif `tooltip_*`. L’apprentissage par survol (modes `auto` et `hover`) associe le nom d’infobulle d’une pile non identifiée à son empreinte et l’écrit dans le dossier de calibration hors Git ; il exige un dossier de calibration. L’apprentissage n’émet aucun clic et la confirmation ne clique jamais seule : le clic du même passage n’a lieu qu’après elle ; qualifié en simulation seulement (passage unique : section 10.77 de `docs/execution-ecran.md`). **Apprentissage en mission (10.54).** Avec `json --screen` ou `mcp --screen`, quand un `transfer_exact` du catalogue est refusé `item_unidentified` (pile non identifiée qui pourrait être l’objet demandé), le moteur survole **uniquement ces piles** (menu de coffre lu ouvert, rien en attente ni suspendu, mode d’identité `auto` ou `hover`), apprend leur identifiant par le nom de l’infobulle et le fichier de langue, enregistre l’empreinte dans le dossier de calibration, puis prend **une** nouvelle décision sur une lecture neuve. Une pile qui reste non identifiée (nom illisible, absent, ambigu, instable) garde le refus `item_unidentified` ; le résultat porte alors la clé additive `learning` (survols tentés, empreintes apprises, budget restant) et le motif en fin de `reason`. Le budget `max_hover_per_mission` est réarmé à chaque `mission_create`, jamais entre deux actions d’une même mission ; `max_hover_per_read` borne chaque appel ; une empreinte déjà tentée n’est pas survolée de nouveau pendant la mission. Jamais de clic, mêmes gardes que tout survol, arrêt d’urgence respecté ; chaque survol est journalisé avec son motif (`mission:<objet>`). Qualifié en simulation seulement. |

**Mods et noms d’objets.** Quand l’instance contient un dossier `mods/`, l’identification par infobulle ajoute les noms d’objets et de blocs des mods (fichiers de langue de la langue active du client, lus en lecture seule dans les jars, sans exécuter de code). Un nom partagé par plusieurs objets reste ambigu et n’identifie rien. Les jars illisibles sont signalés dans `context.mod_names`. Aucune clé de configuration : `build_screen_observer(..., mod_names=False)` coupe cette lecture.

**Détection des chemins du client (ID5).** La position du jar, des actifs et de la police dépend du lanceur : aucune n'est codée en dur. Pour chaque clé **absente** (`font_path`, `client_jar`, source de langue), l'observateur cherche en lecture seule depuis `instance_dir` : le dossier lui-même, ses quatre parents et, dans chacun, `bin`, `.minecraft` et `minecraft`, les dispositions `versions/<v>/<v>.jar`, `libraries/com/mojang/minecraft/<v>/minecraft-<v>-client.jar` et `assets/indexes/<id>.json`. La version `<v>` est `screen.version`, sinon celle de `instance.json` (`mcVersion`), `mmc-pack.json` ou `minecraftinstance.json` si elles s'accordent. Un jar n'est retenu que si son `version.json` interne donne exactement cette version (les jars antérieurs à 1.14, sans ce fichier, se configurent explicitement). L'identifiant d'index d'actifs vient de `versions/<v>/<v>.json` (clés `assetIndex.id` ou `assets` seulement). Une clé configurée l'emporte toujours et n'est jamais recoupée. La police est lue dans le jar détecté (`assets/minecraft/textures/font/ascii.png`) ; la langue `en_us` dans le jar, les autres par l'index d'actifs. **Aucun candidat, ou plusieurs candidats différents (copies identiques exceptées), est un échec explicite** : jamais de choix au hasard. Il figure comme problème `client.jar`, `client.assets` ou `client.version` dans `context.client_paths` (clé additive, absente tant que tout est configuré ou détecté), avec les candidats écartés (emplacements relatifs à l'instance, sans chemin réel), et une erreur seulement si la police manque. Dans ce cas, renseignez la clé explicitement (`client_jar`, `font_path` + `font_member`, `lang_path` ou `assets_dir` + `assets_index`). La détection ne lit jamais la ligne de commande du processus (elle contient le jeton d'accès) ni un fichier de compte (`launcher_accounts*.json`, `accounts*.json`) ; elle n'ouvre que les fichiers cités ci-dessus et n'écrit rien. Changement de comportement : un `client_jar` détecté active l'identification par gabarits sans configuration (désactivable par `"identity": {"mode": "off"}`) ; `detect_paths=False` coupe la détection pour `build_screen_observer`. La version ainsi déduite sert aussi au profil du client (lecture de F3) quand `screen.version` est absente ; sans elle, F3 n'est pas lu (`unknown_format`). Qualifiée en simulation et en lecture seule sur l'instance FTB vanilla 1.20.6, puis en jeu sur une instance Forge 1.20.1 moddée ([bilan 10.56](docs/execution-ecran.md#1056-client-moddé-forge-1201-en-direct)).

Si la langue n’est pas lisible, les titres de coffre retombent sur un **repli** (anglais et français), signalé par un problème `policy.standard_titles` dans `context.resources`. Une calibration d’icônes locale éventuelle est lue sous `reports/screen/` (jamais versionnée).

**Identification par gabarits (ID2).** Avec `client_jar` ou `resource_sources`, l’observateur calcule, à partir des modèles et textures des objets plats du client (à une couche, 16 × 16), un gabarit par objet et l’apparie à chaque case : chaque texel doit être uniforme, la silhouette exacte et l’écart par canal inférieur ou égal à `identity.tolerance`, et un objet n’est rendu que s’il est le seul candidat (plusieurs candidats ou désaccord avec une empreinte apprise : inconnu, motif `identity_ambiguous` ou `identity_conflict`). L’ordre de lecture est : empreinte apprise, puis gabarit, puis inconnu. Les sources sont lues sans jamais être écrites ; une source introuvable, tronquée ou illisible désactive les gabarits (la calibration seule reste active) et figure dans `context.resources` avec le champ `identity.sources`, sans chemin. Les gabarits sont mis en cache dans `reports/screen/identity-<clé>.json` (jamais dans l’instance ni dans une source) ; la clé change quand les sources (taille et date des archives, fichiers des dossiers de pack) ou l’identité du client (version, chargeur, packs, échelle d’interface ; ni résolution ni langue) changent, et un cache illisible est reconstruit. Les blocs rendus en 3D, les œufs et les objets à rendu spécial, teinté, animé ou multicouche peuvent rester inconnus en l’absence d’empreinte apprise. La lecture du charbon par gabarit a été vérifiée en jeu. Le survol, la lecture de `Coal` et le retour du pointeur ont été vérifiés en jeu sur Minecraft Java 1.20.6 vanilla en solo, à l’échelle 4. La confirmation d’un transfert avec `mutating` et l’apprentissage restent à qualifier. [Bilan du survol](docs/execution-ecran.md#1026-lecture-de-linfobulle-après-correction)

La clé facultative **`require_day`** (booléen, à la racine de la configuration, à côté de `chests`) porte la règle « un coffre exige le jour confirmé », qui est une **contrainte de mission** (celle de la ferme à fer l’exige). Absente ou `true` : comportement historique, `walk`, `open` et `transfer_exact` sont retirés tant que la phase n’est pas confirmée à l’écran (ciel et suite continue depuis un réveil). `false` : ces trois capacités ne sont plus retirées pour ce seul motif, et le moteur accepte l’ouverture, la prise et la pose d’un coffre quelle que soit la phase, connue ou non ; `sleep` garde ses exigences (phase et `day_tick`), de même que tous les autres motifs de retrait et la priorité du lit de nuit à la marche lorsque la nuit est confirmée. Une valeur non booléenne refuse la configuration. La règle effective figure dans `asdict(config)` (champ additif `require_day` de `context.permissions` et des reçus, protocole v1 compatible), dans `context.observation.require_day` et dans `limits.require_day` de chaque capacité.

La clé facultative **`pause_stops_time`** (booléen, à la racine de la configuration) indique si le temps du jeu s'arrête sous le menu de pause : `true` en monde solo, `false` sur un serveur (le temps continue). Absente : inconnu, et la pause élargit seulement l'intervalle de l'heure estimée (comportement d'avant). Une valeur non booléenne refuse la configuration ; une configuration existante reste valide sans modification. La valeur n'entre ni dans `asdict(config)` ni dans les reçus, et ne modifie aucune capacité : `mc.py` la transmet à l'observateur écran (`json`, `mcp --screen`, `screen-session`, `observe`). L'heure estimée est exposée à la manageuse par `context.observation.day_clock` (clé additive, backend écran seulement : inconnue jamais devinée, seuils de nuit vanilla à qualifier, simulation seulement, voir [docs/manager.md](docs/manager.md)).

Les clés facultatives **`crafting_tables`** et **`furnaces`** (listes de coordonnées entières `[x, y, z]`, à côté de `chests`) déclarent les établis et les fours que la session autorise ; elles se valident comme `chests` : coordonnées entières dans la zone, sans doublon ni collision entre elles, avec `chests` ou avec `bed`. Absentes, ce sont des listes vides et la configuration existante reste valide telle quelle. Elles figurent dans `asdict(config)` (champs additifs de `context.permissions` et des reçus, protocole v1 compatible). Depuis E8.5 lot 1 (simulation seulement), `open` et `close` du moteur acceptent un établi ou un four déclaré : le bloc visé est relu par F3 (`crafting_table`, `furnace`) à ces coordonnées, la portée et la preuve par l'interface reconnue sont celles d'un coffre, et rien ne s'ouvre hors de la configuration (les descriptions de `open`/`close` du catalogue le disent, sans nouvelle opération ni nouveau champ du protocole v1). `craft`, `smelt`, `collect` et `smelt_status` sont validés par le même moteur mais restent **hors du catalogue de la manageuse** (aucun outil MCP, aucune entrée dans les capacités offertes) : réservés aux sous-missions de l'agent local, exécutés par `ScreenControl` avec le livre de recettes de la session (aussi branché dans `json --screen` et `mcp --screen`). Le module `minecraftia.goals` exécute des buts `craft` et `smelt` en simulation ; voir [fabrication-cuisson.md](docs/fabrication-cuisson.md#e85-lot-1--établi-four-et-buts-dans-le-circuit-du-moteur-simulation-seulement).

`observe` reste en lecture seule jusqu’à `ScreenControl` (E6). Une capture ponctuelle ne dispose pas d’un réveil de référence, donc la phase reste inconnue. Le champ `engine` peut accepter une observation de phase inconnue si les autres contrôles passent. Le sommeil nécessite une nuit confirmée par le ciel et le compteur. Les objets enchantés restent non identifiés. Avec `reducedDebugInfo` ou `options.txt` illisible, seule l’observation reste disponible. La détection de fenêtre, le profil, F3 et la barre d’objets avec les mains vides ont été confrontés à Minecraft 1.20.6 vanilla en solo (FTB). La phase est testée en simulation. [Interface et bilan de qualification](docs/observation-ecran.md#113-première-qualification-en-jeu-minecraft-1206-vanilla-solo-instance-ftb-2026-12-12) · [Détails techniques](docs/control-windows.md#observation-par-écran-lecture-seule)

## Session d’opérateur par écran (`screen-session`)

`screen-session` ouvre une **session interactive journalisée** pour l’opérateur, sans mod ni commande de triche : lecture de l’écran et entrées Windows seulement, sur le modèle de `qualify-game`. Elle est distincte de `json --screen` et `mcp --screen` (voir la section suivante) et n’est jamais exposée par `memory`. Elle ne lit rien et n’envoie aucune entrée tant que vous n’avez pas saisi **ARMER** ; une autre saisie annule la session. Utilisez un monde de qualification isolé et restauré, gardez F8 à portée de main (F8 ou le fichier d’arrêt termine la session après relâchement des entrées) et ne touchez pas au clavier ni à la souris pendant une commande.

```powershell
& $python .\scripts\mc.py screen-session --config .\config.local.json --hwnd $hwnd --focus
```

La configuration porte la clé `screen` (voir ci-dessus) et la zone des coffres de la session. `--focus` donne le premier plan au jeu avant chaque commande, sans aucune entrée de jeu. Le journal JSON est écrit sous `reports/screen-session-<id>.jsonl` (dossier ignoré par Git) : une ligne par commande avec son résultat, les décisions, entrées et preuves de l’entretien. Une commande exécute une action bornée :

| Commande | Effet |
| --- | --- |
| `maintain [pause_exit\|f3_open\|park]` | Un cycle d’entretien : sortie de pause, ouverture de F3 ou stationnement du pointeur (au plus une entrée), puis relecture et preuve. |
| `look <lacet°> <tangage°>` | Regard en un seul mouvement continu calculé par la calibration, prouvé par une lecture F3 (au plus 2 corrections). |
| `open`, `close` | Ouverture du coffre visé et fermeture (Échap), par le même circuit de validation que les autres origines (`Engine.propose`). |
| `pickup <case>`, `place <case> [<objet> <quantité>]` | Prend la pile d’une case ou pose la pile portée dans une case vide par un clic gauche **gardé**. Le pointeur est garé puis la session relit la case et le curseur. Si l’objet est inconnu, la preuve exige que la vignette et la quantité correspondent entre la case et la pile portée. |
| `transfer <case>` | **Qualifié en direct (10.16, 10.20).** Transfère la pile **entière** de la case vers l’autre inventaire (coffre vers joueur ou joueur vers coffre) par **Maj + clic gauche gardé** (mêmes gardes que la prise et la pose, aucune touche numérique). Refus sans entrée si une pile est portée, si la case est vide ou si l’autre inventaire n’a ni case **vide lue** ni pile identique à remplir (`destination_full`), si une case de destination non lue précède l’arrivée, si une pile non identifiée pourrait être l’objet (`item_unidentified`) ou si la répartition dépend d’une taille maximale de pile inconnue. Règle de remplissage modélisée (simulation, à qualifier en direct) : Minecraft remplit d’abord les piles identiques non pleines de l’autre inventaire, dans l’ordre des cases (inversé vers l’inventaire du joueur), puis place tout le reste dans la première case vide ; sans case vide, le reste demeure dans la source. La taille maximale de pile n’est jamais devinée : sans valeur fiable, une pile identique n’est acceptée que si la pile entière y tient avec certitude (une pile du même objet vue dans le menu, ou plus tôt dans la session, en minore la taille ; un maximum prouvé par un débordement lu sert de limite). Preuve par une relecture garée distincte : l’arrivée est comparée à la prédiction (somme exacte, seules les cases prédites changent, source vidée ou réduite du reste prédit, autres cases inchangées ; objet inconnu : vignette et quantité recoupées, sans fusion) ; toute autre différence suspend. Transfert partiel ou autre état : suspension ; rien de changé : effet absent, relecture sans renvoi. Le `transfer_exact` du catalogue (`direction`, `objet`, `quantité`) est exécutable par le même chemin, pour une pile entière de cet objet et de cette quantité, lorsque les deux inventaires sont lus et les objets identifiés. |
| `split <source> <quantité> <case>…` | **E8.2, simulation seulement.** Prise partielle (D2 bis) dans un menu confirmé (coffre, établi, grille 2 x 2 de l’inventaire, four) : déplace exactement `<quantité>` objets **par case de destination** depuis la case source (saisie de la pile, un clic droit par objet, reste reposé dans la source ; pile entière : saisie et pose). La destination est vide, ou porte le même objet avec une place prouvée ; les cases résultat, sortie et armure sont refusées. Refus sans clic si une pile est portée, si la source est vide ou illisible, si la quantité dépasse la pile ou si la place est inconnue. Les clics partent par visites (déplacement et stabilisation du pointeur de 10 ms, clics espacés de 5 ms, appui de 10 ms, attentes précises ; à requalifier en jeu) sous une garde de menu **plus légère** que celle de `pickup` (fenêtre au premier plan, même interface, même géométrie, arrêt d’urgence avant chaque étape), puis une lecture complète curseur garé prouve les quantités. Clic perdu : état d’avant ou d’après relu, pile portée reposée une fois si nécessaire, sinon suspension ; jamais de renvoi. |
| `craft <objet> <n>` | **E8.2, simulation seulement.** Fabrication rapide (D2) de `<n>` exemplaires de `<objet>` (`hopper` ou `minecraft:hopper`) dans l’établi ouvert ou la grille 2 x 2 de l’inventaire, d’après les recettes des jars du client (lues à la première utilisation, lecture seule ; première recette façonnée ou sans forme réalisable avec le stock lu). Remplit chaque case de la recette avec exactement `<n>` objets (prises partielles), vérifie la case résultat lue à l’écran (objet et quantité de la recette : sinon refus **avant la prise**, grille vidée), prend le résultat par Maj + clic gauche (au plus `<n>` clics) et prouve par une lecture complète la consommation exacte et les produits. Refus sans clic : ingrédients insuffisants ou non identifiés, grille ou résultat non vides, curseur non vide, place insuffisante (`crafting_plan.room_for`) même pour un lot minimal, interface non confirmée. `<n>` au-dessus de la pile d’un ingrédient, ou dont les produits ne tiennent pas avec les tailles de pile connues : lots enchaînés, chacun prouvé ; la taille de pile d’un produit inconnue de la table est **apprise en observant le jeu** (borne basse lue, maximum prouvé par un débordement lu, par session, vanilla comme moddé : [Tailles de pile apprises](docs/fabrication-cuisson.md#tailles-de-pile-apprises-e85-simulation-seulement)), le premier lot étant dimensionné avec l’hypothèse prudente. Fabrication partielle ou clic perdu : grille vidée par Maj + clic puis relue (`restored`, `partial`) ou suspension. Sans livre de recettes branché, la commande est refusée. |
| `hover <case>`, `learn [<quantité>…]` | **ID4.** Survol de `Coal` qualifié en direct à l’échelle 4 (10.26) ; confirmation par l’infobulle qualifiée en mission `json` et `mcp --screen` (10.27, 10.28). Apprentissage d’une pile de pierre et réutilisation après redémarrage qualifiés en direct (10.28). `hover` survole une case occupée, lit le nom de l’infobulle puis regare le pointeur. Le déplacement vers la case exige une lecture récente et un curseur prouvé vide. Après un survol refusé ou illisible, le pointeur est regardé au point de stationnement par le même déplacement gardé et prouvé, sans clic ni touche ; quand une grande infobulle recouvre assez du menu pour qu’il ne soit plus établi sur la trame de garde, le retour reste permis tant que la fenêtre est la même, que le curseur visible est encore sur la case survolée et qu’un cadre d’infobulle est visible près de lui (simulation et rejeu seulement). Le **survol** lui-même exige le menu établi sur la trame prise avant le déplacement ; si l'infobulle le masque ensuite sur la trame de survol, le nom n'est lu que sous une garde encadrée : même fenêtre, curseur visible sur la case, interface lue comme le menu attendu ou inconnue (jamais monde, pause ou autre écran), cadre d'infobulle unique entièrement vérifié, puis, après le retour du pointeur, menu attendu relu **inchangé** (mêmes cases, même vignette) sur la trame garée, sinon le nom est rejeté ; toujours un seul déplacement aller et un retour, sans clic ni touche (simulation et rejeu seulement). Sans ces preuves, ou si le retour échoue, la session est suspendue comme avant. `learn` apprend par survol les piles non identifiées (des quantités données, sinon toutes), avec au plus `max_hover_per_read` tentatives par appel et 12 pour la session opérateur. Les empreintes apprises sont enregistrées dans le dossier de calibration. |
| `smelt <objet> <n> [combustible]`, `smelt_status`, `collect`, `smelt_forget` | **E8.3, simulation seulement.** Cuisson au four ouvert (`smelt raw_iron 8` : fer brut ou produit, combustible choisi dans l’inventaire sans gaspillage excessif, ou imposé), réponse immédiate `in_progress` avec délai annoncé, échéance, charge et sortie attendue ; suivi en lecture seule par `smelt_status` (flèche et flamme lues par masque de forme d’après les textures du client, jamais d’entrée pendant l’attente) ; `collect` prend la sortie par un Maj + clic borné quand tout est cuit ou l’échéance passée et le prouve par relecture, sans jamais récupérer à l’aveugle un four modifié ou vidé de l’extérieur ; `smelt_forget` oublie la tâche. Refus sans clic : combustible ou ingrédient insuffisant ou non identifié, four occupé par un autre objet, place insuffisante, plus de 64 objets. Une cuisson à la fois ; `delegate` asynchrone livré au [lot 2 de l’E8.5](docs/fabrication-cuisson.md#e85-lot-2--sous-missions-asynchrones-boucle-à-un-seul-fil-persistance-et-reprise-simulation-seulement) ; hors périmètre : nuit, plusieurs fours, haut fourneau, fumoir. Sans livre de recettes branché, refusé. [Détails](docs/fabrication-cuisson.md#e83--cuisson-au-four-livré-en-simulation-seulement) |
| `sleep`, `time [<secondes>]` | **E8.4, simulation seulement.** `sleep` : une seule action bornée (clic droit sur le lit autorisé visé, de nuit établie par l’observation, mains vides, à portée), exécutée par le même circuit que `open` (commande de la session d’opérateur seulement : `json` et `mcp --screen` ne l’exécutent pas) ; preuve par l’écran du lit lu sur une observation distincte, puis attente du réveil par lectures seules (aucune entrée) jusqu’au réveil (retour en vue de jeu au bord du lit après le séjour au lit ; un ciel de jour lu le confirme, un ciel de nuit l’abandonne) ; quand l’heure est connue (base d’un réveil observé) et annonce la nuit avec sa marge (intervalle entièrement dans [12542, 23459], seuil clair), `sleep` s’y fie **sans lever le regard** ; si elle annonce le jour avec certitude, `not_night` sans bouger ; sinon (heure inconnue, périmée ou ambiguë), le moteur **lève le regard** (jusqu’à 15° au-dessus de l’horizontale, durée totale bornée à 15 s et mesurée) pour lire le ciel, revient exactement sur le lit et ne clique que si le ciel levé est « nuit » **et** si le lit autorisé est de nouveau le bloc visé relu par F3 ; refus sans clic si le ciel est « jour » (`not_night`), indécidable, si le retour sur le lit n’est pas confirmé ou si la durée est dépassée ; l’heure estimée qui dit « jour » avec certitude refuse sans bouger ; **risque accepté** : au premier sommeil d’une session neuve, un ciel de nuit lu suffit sans heure connue ; refus lisibles sans clic (pas la nuit, phase illisible, mains pleines, lit non visé, non autorisé ou trop loin) ; un clic sans effet reste « incertain » (monstres proches ou lit occupé non lus : le message de la barre d’action n’est pas reconnu). `time` : lecture seule de l’heure du jeu estimée (ticks du jour, incertitude, temps avant la nuit et avant l’aube ; inconnue sans base fiable, jamais devinée) ; avec une durée, « la tâche finit-elle avant la nuit ? » et « faut-il dormir ? ». Aucune modification du protocole. [Détails](docs/fabrication-cuisson.md#e84--heure-du-jeu-et-action-de-dormir-livré-en-simulation-seulement) |
| `reconcile`, `resume` | Relit sans entrée un effet resté sans preuve ; lève une suspension après examen. |
| `observe`, `status`, `help`, `quit` | Lecture seule, état, aide, fin. |

**Diagnostic d’un refus de stationnement après une pose.** Le motif publié reste `park_context_changed`. L’entrée `aborted` du journal porte en plus un champ `data` (valeurs scalaires seulement) : `check` nomme le contrôle en échec (`park_window_changed`, `park_window_state`, `park_cursor_changed`, `park_frame_order`, `park_read_stale`, `park_panel_changed` pour la confirmation de l’exécuteur ; `park_interface_state`, `park_session_changed`, `park_world_changed`, `park_read_order`, `park_problems`, `park_menu_identity`, `park_geometry` et les contrôles de fenêtre pour la décision), avec les `seq` et âges (ms) de la lecture de décision et de la trame refusée, les champs du curseur qui diffèrent, ou, pour le panneau, le nombre de pixels différents, leur boîte englobante dans le panneau et l’écart maximal par canal. Option facultative `--trace-dir <dossier>` : le dossier doit se trouver sous `reports/` ou `captures/` (ignorés par Git) ; la trame de décision et la trame refusée y sont alors écrites en PNG. Sans cette option, aucun fichier n’est écrit.

Pour `open` et `close`, si le menu d’un coffre déjà ouvert est lu avec des cases sous le curseur, la session gare d’abord le pointeur (un déplacement gardé, prouvé et journalisé, aucun bouton), comme `json --screen`, puis lit et exécute ; si ce stationnement n’est pas prouvé, la commande est refusée sans autre entrée.

Aucune entrée n’est renvoyée automatiquement. Un effet absent, ambigu ou une entrée interrompue bloque toute autre action jusqu’à `reconcile` (ou `resume`). `split` et `craft` suivent la même règle (`reconcile` relit sans aucun clic ; pour un lot interrompu, il rapporte l’état de la grille et de l’inventaire). Entre deux visites d’un lot `split` ou `craft`, la confirmation d’écran n’est prise qu’au début, à la fin et avant la prise : la garde de l’exécuteur (fenêtre, premier plan, arrêt d’urgence) joue seule entre les deux ; le curseur est garé avant la lecture s’il n’est pas prouvé vide, et reste refusé sans clic s’il demeure illisible (détails dans [fabrication-cuisson.md](docs/fabrication-cuisson.md)). Gardez le processus ouvert pendant toute la séquence `open`, `pickup`, `place`, `close` afin de conserver les preuves en attente (`open`, `transfer`, `close` de même). L’entretien, le regard et le clic gardé de prise et de pose ont été qualifiés en direct. La qualification de la séquence complète avec `screen-session` reste partielle. [Bilan de qualification](docs/execution-ecran.md#106-correctifs-de-la-session-e64-en-simulation)

## Piloter le backend écran par `json` et `mcp` (`--screen`)

`json --screen` et `mcp --screen` (lot E6.6) pilotent **le même moteur et le même circuit de validation** (`Engine.propose`) que les autres origines, avec le backend écran : lecture de l’écran et **entrées Windows réelles**, sans mod, commande ni droit d’opérateur. Sans `--screen`, rien ne change (simulation, Forge). L’option exige `--world`, est exclusive avec `--telemetry`, `--scenario` et `--qualified-trial`, et **`memory --backend screen` reste exclu** (la commande `memory` n’expose pas l’écran ; décision du joueur, à rouvrir après un parcours de bout en bout par la manageuse).

```powershell
& $python .\scripts\mc.py json --screen --world MinecraftIA-Qualification --config .\config.local.json --hwnd $hwnd
& $python .\scripts\mc.py mcp  --screen --world MinecraftIA-Qualification --config .\config.local.json --hwnd $hwnd
```

- **Connexion de la manageuse.** Même flux JSON Lines ou MCP stdio qu’avec les autres backends, donc les mêmes opérations durables (`context`, `state`, `memory`, `mission_*`, `delegate`, `execute`, `request_*`) ; la configuration porte la clé `screen` (voir ci-dessus) et la zone des coffres. Lisez `state` d’abord : tant qu’aucune lecture n’a eu lieu, `capabilities` est vide et `context.observation.mode` vaut `observe_only`. Copiez `session_id` et `tick` de `state` dans `observation` : la lecture doit dater de moins de 1,5 s au moment de l’action.
- **Mémoire.** `--world` est obligatoire. La mémoire est celle des autres backends (`--memory`, défaut `reports/worlds.sqlite3`, même format, aucune migration) ; seul l’identifiant de monde change : il est préfixé **`screen.`** (monde `screen.<--world>`, comme `forge.` et `simulation.` pour les autres sources). `mission_advance` (avance automatique par marche) n’est pas applicable, car ce backend n’exécute ni `walk` ni `navigate` : la manageuse définit ses critères (`mission_define`) et agit par `execute`, `mission_execute` et `delegate`, puis `mission_verify`. Pour enchaîner plusieurs actions (ouvrir, transférer, fermer), déléguez une **sous-mission** (`delegate` avec `criteria.steps`) : les étapes s’exécutent dans un seul appel, sans les délais de réflexion de la manageuse entre deux lectures ([sous-mission déléguée](docs/manager.md#sous-mission-déléguée-delegate-avec-criteriasteps)). Pour un **but** de fabrication ou de cuisson (`criteria.goal`), la sous-mission est **asynchrone** : réponse immédiate `in_progress`, suivi par `request_status`, annulation par `request_cancel`, et aucune observation pour la manageuse avant l’échéance annoncée (`sub_mission_active`) ; `recipe` lit les recettes sans observation ([détails](docs/manager.md#sous-mission-asynchrone-delegate-avec-criteriagoal-e85-lot-2), simulation seulement). Un menu de coffre, d’établi, de four ou d’inventaire resté ouvert (arrêt d’urgence précédent) est fermé par la sous-mission elle-même au démarrage, par un seul `close` compté dans ses actions ; refus sans entrée si le curseur porte une pile (`carried_stack`) ou si le menu est inconnu, la pause ou le lit ([détails](docs/fabrication-cuisson.md), simulation seulement).
- **Capacités.** Seules les actions exécutables et qualifiées du backend sont offertes : `open`, `close`, `target` et `transfer_exact` (pile entière). `target` (E8.5 lot 3) vise le centre d’un bloc déclaré (coffre, établi, four, lit) **à portée**, par le regard déjà qualifié ; le bloc visé et son type lus par F3 sur une observation distincte sont la preuve, et un obstacle entre l’œil et le bloc donne un refus sans clic. Elle ne déplace jamais le joueur et n’est qualifiée qu’en simulation. `look`, `navigate`, `walk` et `sleep` ne sont pas exécutables par ce backend (`sleep` l’est seulement dans la session d’opérateur). Le regard, la sortie de pause et l’ouverture de F3 restent des commandes de `screen-session` : préparez la vue (F3 ouvert, coffre visé) avant de passer au flux. Le stationnement du pointeur, lui, est interne : quand un menu de coffre est lu ouvert avec des cases cachées sous le curseur, une lecture hors effet en attente fait d’abord garer le pointeur (un déplacement gardé, prouvé et journalisé, aucun bouton), puis relit. Jamais en vue de jeu, jamais pendant une suspension, un clic sans preuve ou un effet en attente.
- **Garde-fous.** Pas d’armement par saisie : l’entrée standard est le canal du protocole. L’armement équivaut à `--screen` explicite, à la clé `screen` de la configuration et à une fenêtre choisie **sans ambiguïté** (`--hwnd`, clé `window` ou défauts), vérifiés avant toute lecture ou entrée ; un message sur l’erreur standard le rappelle. Verrou d’entrées unique (une seule session d’entrées par machine), arrêt par **F8** ou fichier d’arrêt (les entrées sont relâchées ; le service s’arrête avant la requête suivante) et relâchement garanti à la sortie, même en cas d’erreur. Journal JSON Lines sous `reports/screen-json-<id>.jsonl` ou `screen-mcp-<id>.jsonl` (dossier ignoré par Git) : requêtes, réponses et entrées de journal du backend (dont `auto_park_before_read`). Une action sans observation récente ou sans capacité offerte est refusée **avant** toute entrée. Aucune entrée n’est renvoyée : un effet non prouvé (`uncertain`) bloque toute action suivante jusqu’à `request_reconcile`, qui relit sans cliquer (le pointeur est d’abord garé, aucun bouton) ; un effet sans preuve reste bloquant.
- **Verrou d’entrées déjà pris.** Un seul processus à la fois pilote les entrées Windows. Si un second `json --screen` ou `mcp --screen` démarre alors qu’une autre session cliente garde son serveur ouvert, il s’arrête sans rien envoyer : message en français sur l’erreur standard (cause probable et quoi faire), erreur de protocole de code stable `input_lock_held` sur la sortie du serveur, code de sortie 1. Fermez la session qui garde le serveur, puis relancez ([protocole](docs/manager.md#codes-derreur-stables-ajout-additif-v1-2026-12-15)).
- **Premier plan.** Une manageuse hébergée dans une application de bureau qui reprend le premier plan fait mettre Minecraft en pause (réglage du client) et le moteur refuse alors sans entrée, avec le code stable `focus_lost`. `context.foreground` indique l’état connu ; préférez une manageuse sans fenêtre ou sur un autre écran, ou rendez le premier plan au jeu avant de relancer.
- **Ce qui est qualifié.** `open`, `close` et `transfer_exact` sont qualifiés en direct (Minecraft 1.20.6 vanilla en solo et Forge 1.20.1 en solo, monde de qualification isolé ; aucun serveur multijoueur n’est qualifié), y compris par le chemin du catalogue et les deux transports `json`/`mcp --screen` : dépôt puis reprise d’une pile entière d’un objet plat identifié par gabarit (`client_jar`), à l’échelle 4. Restent en simulation : `request_reconcile` après un clic réel sans preuve, les échelles 2 et 3 et les objets non plats. Niveau par capacité : `context.observation.execution`. Une pile non identifiée voisine (objet inconnu, quantité lue) ne bloque plus le transfert d’un objet identifié tant qu’elle ne peut pas être cet objet ; sinon `execute` répond `refused` avec une raison `item_unidentified`, sans entrée (simulation seulement : à qualifier en direct). Dénombrement : `context.observation.identity`. [Bilan](docs/execution-ecran.md#1020-dépôt-puis-reprise-par-json---screen-et-mcp---screen)

## Abandonner une attente (`abandon`, réservé au joueur)

Une requête restée incertaine (par exemple `open` émis puis processus terminé) bloque toute action du monde de mémoire tant que `request_reconcile` ne prouve pas l’effet dans la même fenêtre. Quand la fenêtre a disparu, le blocage serait définitif : le joueur peut alors **abandonner l’attente** depuis un terminal, jamais la manageuse.

```powershell
& $python .\scripts\mc.py abandon --world MinecraftIA-Qualification --request-id <id> [--backend screen] [--config .\config.local.json] [--memory <base.sqlite3>]
```

- **Opérateur seulement.** La commande n’existe ni dans `json` ni dans `mcp` (aucune opération ni outil, protocole v1 inchangé). Elle affiche la requête (identifiant, action, statut, âge, mission) puis exige la saisie de **ABANDONNER** ; toute autre saisie annule sans rien changer. `--backend` vaut `screen` par défaut, `--config` fournit la dimension (celle de `config.example.json` sinon).
- **Effet.** La requête passe au statut `abandoned` avec un résultat `unknown` : l’effet n’est noté ni confirmé ni absent. La mission concernée reste suspendue (`mission_status` : `status: suspended`, `abandoned_request_id`, `suspension_reason`) jusqu’à une nouvelle requête ; le monde de mémoire est libéré et l’action suivante repart d’une observation fraîche, sous un **nouvel identifiant**.
- **Garde-fous.** Aucune entrée n’est envoyée ni renvoyée et aucune fenêtre n’est ouverte ; l’ancien identifiant n’est jamais rejoué. Une requête terminée (confirmée, refusée) ne peut pas être abandonnée ; un second abandon rend l’enregistrement sans rien changer ; seule la requête désignée du monde désigné est touchée. Chaque tentative est journalisée sous `reports/abandon-<id>.jsonl` (ignoré par Git). Vérifiez l’état du jeu avant de continuer : un processus `json`/`mcp` encore ouvert garde son attente interne et doit être relancé.

## Préparer une zone et une session

1. Sur une **instance de qualification distincte**, relevez dans F3 les coordonnées `XYZ` du point de départ. Copiez [config.example.json](config.example.json) vers `config.local.json` et remplacez toutes les coordonnées fictives. `base_min` et `base_max` délimitent un volume rectangulaire inspecté entièrement dans la base. `radius` est un rayon **3D** limité à 20 blocs autour de `origin`. `max_travel` réserve une marge pour le pas et l’inertie, à qualifier sur ce terrain. Renseignez les coordonnées entières du lit et de chaque coffre autorisé, telles qu’affichées dans `Targeted Block`. Pour un double coffre, renseignez les deux moitiés si elles peuvent être visées.
2. **Limite actuelle**, appelée à disparaître : le contrôleur envoie des touches physiques fixes et suppose les raccourcis par défaut. L’objectif est qu’il s’adapte aux réglages du client sans les modifier (voir l’[état du projet](docs/pilotage/etat.md)). En attendant, sur ce profil, désaffectez **Attaque/Détruire**, désactivez l’entrée brute de la souris et l’inversion de la souris, puis vérifiez que la touche physique à l’emplacement **W** d’un clavier QWERTY correspond à Avancer, que **clic droit** correspond à Utiliser et que **Maj + clic gauche** transfère une pile dans un coffre standard. Vérifiez aussi l’absence de conflits avec les raccourcis des mods éventuels et réservez **F8** et **F9**. Le jeu doit rester dans la même vue quand vous basculez vers le terminal, ce qui peut nécessiter de désactiver manuellement la pause à la perte de focus sur le profil de test.
3. Choisissez un trajet plat, sec, dégagé, sans portes de sortie, portails, rebords, eau, glace, convoyeurs, mobs ni autres causes de mouvement imprévu. Gardez une case de barre rapide vide et la main secondaire vide pour l’ouverture et le lit. Vérifiez que F3 reste lisible sur les écrans dont vous avez besoin et disposez d’un indicateur fiable du jour et de la nuit. Utilisez la procédure de [qualification](docs/control-windows.md#qualification-hors-du-monde-réel) avant tout emploi dans la base.
4. Lancez la session, confirmez les réglages avec `ARMER`, puis suivez les invitations du terminal.

```powershell
Copy-Item .\config.example.json .\config.local.json
# Renseigner config.local.json avant le lancement.
& $python .\scripts\mc.py session --config .\config.local.json --hwnd $hwnd
```

## Observer, agir, vérifier

Pour observer, rendez le jeu actif et appuyez puis relâchez **F9**. Consultez le PNG natif indiqué et transcrivez les coordonnées et angles de F3, avec des points décimaux. Ajoutez la dimension, la phase `jour` ou `nuit`, la vue `jeu`, `coffre` ou `lit` et l’état des mains. Pour `open` et `sleep`, ajoutez les trois coordonnées du bloc visé et vérifiez son type à l’écran. Exemple au format attendu :

```text
100.500 65.000 100.500 0.0 0.0 minecraft:overworld jour jeu immobile vides 102 65 100
```

Si le monde affiche un tick du cycle horaire, vous pouvez l’enregistrer sous la forme `jour@6000`. Certains modpacks ajoutent une minicarte ou une horloge : identifiez sur deux captures l’indication qui suit le temps du monde avant de l’utiliser pour la phase. Sur un client vanilla, utilisez un indicateur fiable du monde (ciel, horloge en main). Relevez les coordonnées décimales et les angles dans F3. Le compteur `Day` de F3 donne le numéro du jour. Tapez `?` si une donnée indispensable est illisible ou incertaine.

Saisissez une commande dans le terminal. Revenez au jeu puis pressez **F9 uniquement si l’observation est toujours exacte**, y compris la phase, l’immobilité, la vue et le chemin. Le contrôleur recapture, limite la validité de la confirmation et envoie l’action. Gardez le jeu au premier plan, sans toucher à la souris ni au clavier jusqu’à la capture après action. Transcrivez le résultat au terminal pour débloquer la commande suivante.

| Commande | Effet attendu et contrôle |
| --- | --- |
| `observe` | Nouvelle capture et lecture passive, par exemple pour actualiser la phase. La vue et la position doivent correspondre à la dernière observation. |
| `walk 80` | Un pas en avant, de 50 à 120 ms. Vérifie la marge dans la base et dans le rayon, puis le sens et l’amplitude du déplacement et le maintien de la caméra. |
| `look 5 -4` | Petit mouvement de caméra. Vérifie les axes et le sens des angles F3 ainsi qu’une position stable. |
| `open` / `close` | Ouvre un coffre autorisé de jour, avec les deux mains vides, ou ferme la vue coffre. Vérifie la transition d’écran. |
| `take X Y` / `deposit X Y` | De jour, transfère une pile entière depuis un emplacement du coffre ou de l’inventaire joueur. Donnez le centre de la case en pixels du PNG **natif**, l’identifiant et la quantité de l’objet. Vérifiez le même coffre, la bonne case et le curseur vide avant F9, puis saisissez l’identifiant et les deux variations de quantité observées. |
| `sleep` | De nuit, utilise le lit configuré à portée et les deux mains vides. Confirmez le sommeil, ou le réveil si les deux états ont été observés. La marche de nuit exige une direction proche de celle du lit et une distance au lit qui diminue. |
| `quit` | Termine la session au prochain prompt. |

Un PNG par observation figure dans `captures/session-…/`. Le journal JSONL de `reports/` contient les lectures, la préparation des actions, les envois, les validations et les motifs d’arrêt. Un transfert mal confirmé ou un déplacement inattendu peut déjà avoir eu un effet. Vérifiez la capture et l’état réel avant toute reprise.

## Arrêter et reprendre

**F8** pendant l’attente de F9 ou l’envoi interrompt les actions et active le verrou d’arrêt. Depuis un autre terminal, `stop` active ce même verrou à tout moment. **Ctrl+C** interrompt la session. Le moteur tente de relâcher chaque entrée qu’il a acquise et un processus de secours surveille l’action.

```powershell
& $python .\scripts\mc.py stop
# Après fermeture de la session et nouvelle observation passive :
& $python .\scripts\mc.py reset-stop
& $python .\scripts\mc.py session --config .\config.local.json --hwnd $hwnd --resume
```

`reset-stop` exige que la session précédente ait libéré son verrou. `--resume` garde l’origine du même fichier et repart d’une nouvelle lecture en vue de jeu dans la zone. Sans `--resume`, la première lecture doit correspondre au départ configuré.

## Vérification et limites

```powershell
& $python -m ruff check runtime scripts src tests
& $python -m unittest discover -s tests -v
& $python -m compileall -q scripts runtime src tests
& $python -m pip check
```

Les tests simulent les entrées, la perte de focus, la libération partielle et les lectures. La [qualification Win32 et Minecraft](docs/control-windows.md#qualification-hors-du-monde-réel) s’effectue sur une fenêtre témoin, puis dans un monde de test isolé : instance vanilla de référence, puis chaque client moddé ou serveur ciblé. Les commandes `act` brutes ont été retirées des points d’entrée.

La lecture des coordonnées, de l’heure et des objets nécessite encore un opérateur pour les sessions d’action (la lecture automatique de l’écran est en lecture seule, voir `observe`). Si un menu masque F3 ou si les coordonnées ne peuvent être obtenues de manière fiable, la session s’arrête. Le volume, les vérifications avant/après et les marges bornent les **intentions de déplacement** sous les conditions qualifiées. Des forces du jeu, le lag, une interface moddée inattendue ou un changement entre deux captures peuvent produire un effet impossible à intercepter côté Windows. La lecture automatique de l’écran doit réduire la part de l’opérateur sans mod ; sur un serveur avec `reducedDebugInfo`, les coordonnées F3 sont masquées et les capacités qui en dépendent sont retirées du catalogue.

L’adaptateur Forge facultatif (`json --telemetry`) publie des observations sur une instance Direwolf20 sans ouvrir de capacités de jeu ; il sert de référence de qualification et n’est requis par aucune capacité. Le mode assisté de qualification lie chaque action offerte à un reçu établi dans la connexion courante. [Guide Forge](docs/forge-telemetry.md)

## Provenance

L’adaptateur Win32 dérive de [Codex-Minecraft-Gameplay](https://github.com/wz1119/Codex-Minecraft-Gameplay), sous licence Apache 2.0. Les notices et la licence figurent dans [docs](docs/upstream.md).
