# MinecraftIA

Moteur de missions pour **Minecraft Java sous Windows**, ciblant **FTB Presents Direwolf20 1.20.1**. Une IA manageuse externe peut traduire la demande du joueur en critères de réussite, consulter l’état et la mémoire du monde, puis piloter le moteur ou déléguer des actions à un modèle local. Le catalogue et les preuves disponibles dépendent du backend.

- [Connexion de la manageuse, suivi des missions et reprise](docs/manager.md)
- [Installation et mesure du modèle local](docs/local-model.md)
- [Qualification Windows](docs/control-windows.md) et [adaptateur Forge](docs/forge-telemetry.md)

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

Ajoutez `--world <nom>` à `json` ou `mcp` pour ouvrir une session persistante. Les opérations `context`, `mission_create`, `mission_define`, `mission_status` et `mission_verify` y structurent les missions. Le mode historique ci-dessous reste disponible quand `--world` est omis. [Protocole des missions](docs/manager.md)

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

Utilisez Python 3.12. Si nécessaire, créez l’environnement avec `py -3.12 -m venv .venv` ou avec le chemin de votre installation Python. La bibliothèque standard suffit pour la capture GDI et l’encodage PNG.

Attribuez à `$hwnd` la valeur du champ `hwnd` de la fenêtre voulue dans `status`. Avec une seule fenêtre Java vérifiée, `--hwnd` est facultatif. Si Windows refuse de lire l’exécutable et que `requires_hwnd` vaut `true`, vérifiez le titre FTB et la classe GLFW, puis indiquez explicitement le handle. `capture` attend cinq secondes par défaut pour vous laisser passer au jeu. Cette commande reste disponible après un arrêt et n’envoie aucune entrée. Utilisez un client en mode fenêtré, entièrement visible, sans superposition ni changement de résolution pendant les actions.

## Préparer une zone et une session

1. Sur une **instance de qualification distincte**, relevez dans F3 les coordonnées `XYZ` du point de départ. Copiez [config.example.json](config.example.json) vers `config.local.json` et remplacez toutes les coordonnées fictives. `base_min` et `base_max` délimitent un volume rectangulaire inspecté entièrement dans la base. `radius` est un rayon **3D** limité à 20 blocs autour de `origin`. `max_travel` réserve une marge pour le pas et l’inertie, à qualifier sur ce terrain. Renseignez les coordonnées entières du lit et de chaque coffre autorisé, telles qu’affichées dans `Targeted Block`. Pour un double coffre, renseignez les deux moitiés si elles peuvent être visées.
2. Sur ce profil, désaffectez **Attaque/Détruire**, désactivez l’entrée brute de la souris et l’inversion de la souris, puis vérifiez que la touche physique à l’emplacement **W** d’un clavier QWERTY correspond à Avancer, que **clic droit** correspond à Utiliser et que **Maj + clic gauche** transfère une pile dans un coffre standard. Vérifiez aussi l’absence de conflits avec les raccourcis Forge et réservez **F8** et **F9**. Le jeu doit rester dans la même vue quand vous basculez vers le terminal, ce qui peut nécessiter de désactiver manuellement la pause à la perte de focus sur le profil de test.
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

Si le monde affiche un tick du cycle horaire, vous pouvez l’enregistrer sous la forme `jour@6000`. La capture passive du client Direwolf20 montre deux indications horaires sous la minicarte. Identifiez sur deux captures celle qui suit le temps du monde et utilisez-la pour la phase. Les coordonnées entières de la minicarte servent au repérage. Relevez les coordonnées décimales et les angles dans F3. Le compteur `Day` de F3 donne le numéro du jour. Tapez `?` si une donnée indispensable est illisible ou incertaine.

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
& $python -m unittest discover -s tests -v
& $python -m compileall -q scripts runtime src tests
& $python -m pip check
```

Les tests simulent les entrées, la perte de focus, la libération partielle et les lectures. La [qualification Win32 et Minecraft](docs/control-windows.md#qualification-hors-du-monde-réel) s’effectue sur une fenêtre témoin, puis dans un monde de test isolé avec le modpack exact. Les commandes `act` brutes ont été retirées des points d’entrée.

La lecture des coordonnées, de l’heure et des objets nécessite un opérateur. Si un menu masque F3 ou si les coordonnées ne peuvent être obtenues de manière fiable, la session s’arrête. Le volume, les vérifications avant/après et les marges bornent les **intentions de déplacement** sous les conditions qualifiées. Des forces du jeu, le lag, une interface Forge inattendue ou un changement entre deux captures peuvent produire un effet impossible à intercepter côté Windows. Une garantie continue de confinement ou une collecte autonome nécessite une intégration instrumentée côté Minecraft.

La lecture Forge par `json --telemetry` publie des observations sans ouvrir de capacités de jeu. Le mode assisté de qualification lie chaque action offerte à un reçu établi dans la connexion courante. [Guide Forge](docs/forge-telemetry.md)

## Provenance

L’adaptateur Win32 dérive de [Codex-Minecraft-Gameplay](https://github.com/wz1119/Codex-Minecraft-Gameplay), sous licence Apache 2.0. Les notices et la licence figurent dans [docs](docs/upstream.md).
