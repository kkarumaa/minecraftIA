# Installer et qualifier un modèle local

MinecraftIA utilise Python 3.12 et un service d’inférence accessible sur la boucle locale. Le profil de modèle est indépendant de la géométrie du monde. Les poids restent dans le stockage du moteur. L’installateur du moteur, les rapports et la configuration active sont des données locales.

## Préparer Windows

Depuis la racine, créer l’environnement Python si nécessaire.

```powershell
py -3.12 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip check
```

Une installation Ollama existante peut être réutilisée. Pour reproduire la version Windows x64 essayée, préparer la distribution portable 0.40.21 dans le stockage local du compte. Le hash est publié avec la version. AMD et Windows ARM disposent aussi de distributions officielles. [Version et sommes de contrôle](https://github.com/ollama/ollama/releases/tag/v0.40.21), [installation Windows](https://docs.ollama.com/windows).

```powershell
$ollamaRoot = Join-Path $env:LOCALAPPDATA 'MinecraftIA'
$archive = Join-Path $ollamaRoot 'ollama-windows-amd64-0.40.21.zip'
$ollamaDir = Join-Path $ollamaRoot 'ollama-0.40.21'
New-Item -ItemType Directory -Force -Path $ollamaRoot | Out-Null
if (!(Test-Path -LiteralPath $archive)) {
    Invoke-WebRequest -Uri 'https://github.com/ollama/ollama/releases/download/v0.40.21/ollama-windows-amd64.zip' -OutFile $archive
}
$expected = 'FA72024C5EFEA1161A595D09838E045F2A100FEB8AB0C01F4D5B3C9D92C64130'
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expected) {
    throw 'Archive Ollama de somme SHA256 inattendue.'
}
Expand-Archive -LiteralPath $archive -DestinationPath $ollamaDir -Force
$ollama = Join-Path $ollamaDir 'ollama.exe'
if ((Get-AuthenticodeSignature -LiteralPath $ollama).Status -ne 'Valid') {
    throw 'Signature de l’exécutable Ollama invalide.'
}
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_MODELS = Join-Path $ollamaRoot 'models'
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_KEEP_ALIVE = '2m'
& $ollama serve
```

Gardez ce terminal ouvert pendant l’inférence. Les variables demandent un seul modèle, un seul traitement à la fois et le déchargement après deux minutes d’inactivité. Le stockage des poids peut occuper plusieurs gigaoctets.

## Choisir et confirmer dans un autre terminal

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python .\scripts\mc.py setup-local
& $python .\scripts\mc.py setup-local --confirm
# Si les poids choisis manquent et que vous acceptez leur téléchargement
& $python .\scripts\mc.py setup-local --profile gpu-limite --confirm --pull
```

La prévisualisation lit le nombre de processeurs, la RAM totale et libre sous Windows et, si `nvidia-smi` est disponible, la VRAM totale et libre par carte. L’espace disque mesuré est celui du chemin `OLLAMA_MODELS` du terminal, ou du chemin par défaut quand cette variable est absente. Les options `--minecraft-ram-gib` et `--minecraft-vram-gib` réservent par défaut 8 et 4 Gio sur les ressources libres observées. Adaptez-les à l’allocation Java et au rendu prévu. Une mesure VRAM indisponible laisse les profils GPU au choix explicite. La recommandation est une estimation de capacité mémoire et reste prudente quand le jeu consomme déjà une partie de la mémoire.

| Profil fourni | Modèle | Contexte | Estimation minimale après réserve, RAM / VRAM |
| --- | --- | ---: | --- |
| `cpu` | `qwen2.5:1.5b` | 4 096 | 3 / 0 Gio |
| `gpu-limite` | `qwen3.5:4b` | 4 096 | 4 / 5 Gio |
| `gpu-standard` | `qwen3.5:9b` | 4 096 | 5 / 9 Gio |
| `gpu-plus` | `gemma4:12b` | 8 192 | 6 / 13 Gio |

`--profile` choisit un profil. `--profiles` lit un autre fichier v1, par exemple pour changer le tag local ou le port. Le service doit rester sur `127.0.0.1` ou `::1`. Une recommandation seule ne contacte aucun service et ne modifie aucun fichier. `--confirm` démarre la qualification avec les poids installés et conserve les résultats dans `reports/inference.local.json` par défaut. `--pull` autorise le service local à télécharger les poids manquants.

```powershell
& $python .\scripts\mc.py setup-local --profiles .\reports\inference.local.json --profile gpu-limite --confirm
& $python .\scripts\mc.py json --agent-config .\reports\inference.local.json
& $python .\scripts\mc.py benchmark --agent-config .\reports\inference.local.json --profile gpu-limite --trials 2
```

La première commande actualise le profil choisi et conserve les autres profils présents dans le fichier. Le second processus reçoit les demandes JSON de la manageuse. Le benchmark mesure la composition d’actions sur les coffres fictifs et conserve la trace des décisions, refus, reprises et variations de stock.

## Interpréter le profil

- `qualification.evidence.identity` contient la version du moteur, le digest de manifeste et la taille des poids. Un changement d’identité, de réglages ou des consignes système d’inférence invalide le rapport actif. Une connexion indisponible conserve les mesures historiques avec le statut `unavailable`. Relancez la qualification pour actualiser les résultats.
- `placement` donne le contexte et la mémoire occupée observés par l’API du moteur. `loaded_before_first_probe` distingue un premier essai avec ou sans chargement préalable. Les latences incluent l’aller-retour par le moteur. Le premier délai inclut éventuellement le chargement des poids et l’initialisation GPU. [Modèles en mémoire](https://docs.ollama.com/api/ps).
- `probes.qualified` liste les cas qui réussissent à chaque essai. Les cas couvrent la visée, le prochain pas, l’ouverture, la prise et le dépôt, la fermeture à la nuit, le lit et l’abstention. Pour chaque décision, le code contrôle le schéma et le moteur simulé vérifie l’effet attendu. `valid_structured_responses` compte aussi les propositions au bon format dont le choix est incorrect. [Sorties structurées](https://docs.ollama.com/capabilities/structured-outputs).
- `recommended_granularity` indique à la manageuse les types d’objectifs et le budget vérifiés. Déléguez une étape courte avec un critère observable et un cas qualifié. Les calculs de quantités, les bornes et les règles de validation restent dans le moteur. Les résultats décrivent les poids utilisés avec l’état simulé. Le partage réel des ressources avec le client Minecraft (vanilla ou moddé) et la composition des missions exigent leurs propres mesures.

Le contrat Python `LocalAgent` accepte un objectif, une observation et le catalogue actif. `load_agent(..., engines=...)` accepte une table de fabriques pour sélectionner un autre moteur par la clé `engine`. L’adaptateur Ollama fourni expose aussi l’identité et le placement de ses poids pour la procédure de qualification.

## Choix des buts (contrat et mesure, lot 1 ; branchement, lot 2)

Quand un but expose un moment de choix (`choice_unqualified`), c’est le modèle local qui tranche. Trois sortes existent : `fuel` (combustible, options `{item, count, wasted_ticks}`), `variant` (essence de bois ou variante d’un ingrédient) et `sleep_or_continue` (`sleep` ou `continue`, avec `verdict` et `advice`). Le lot 1 définit le contrat et la mesure ; le lot 2 les branche dans les sous-missions (ci-dessous).

- **Contrat.** `LocalAgent.choose(choice, objective, context)` reçoit le choix tel que `goals.py` le produit, le texte de l’objectif de la sous-mission (non vide, 2 000 caractères au plus) et un contexte court (objet JSON). `OllamaAgent.choose` envoie une sortie structurée dont le schéma énumère les identifiants des options (l’objet pour `fuel`, l’option elle-même pour les deux autres) et répond `{"kind": "choice", "option", "reason"}`. Le code revalide : l’option doit appartenir à la liste et le motif tenir en 240 caractères.
- **Pas de choix.** Toute autre issue est `{"kind": "no_choice", "code", "reason"}`, jamais une option par défaut : `invalid_request` (choix, objectif ou délai illisibles, aucune requête envoyée), `timeout`, `service_error` (connexion, HTTP, modèle absent) ou `invalid_response` (JSON invalide, option hors liste, réponse tronquée). Le délai vaut `timeout_seconds` du profil, ou `choice_timeout_seconds` (champ facultatif du profil, 0 à 600 s), ou le paramètre `timeout_seconds` de l’appel.
- **Sondes.** `src/minecraftia/choices.py` définit neuf cas, sans Minecraft, construits avec `fuel_options` et `night_choice` réels et la forme de `find_choices` : par sorte, deux préférences explicites opposées et un cas sans préférence (toute option valide est acceptée). Les options tournent d’un rang à chaque essai pour qu’aucune position ne suffise. Cas : `fuel_logs_preferred`, `fuel_coal_preferred`, `fuel_no_preference`, `variant_oak_preferred`, `variant_spruce_preferred`, `variant_no_preference`, `sleep_declined`, `sleep_if_night_falls`, `sleep_no_preference`.
- **Mesure.** Avec Ollama lancé et le profil déjà qualifié par `setup-local --confirm` :

```powershell
& $python .\scripts\mc.py qualify-choices --profiles .\reports\inference.local.json --profile gpu-standard --trials 2
```

  `--output` écrit ailleurs, `--choice-timeout` borne chaque choix (secondes). La commande refuse un profil non qualifié ou dont les poids ou réglages ont changé, et laisse le fichier intact si aucune réponse structurée n’est obtenue. Relancer `setup-local --confirm` remplace le rapport et efface la section `choices` : relancer alors `qualify-choices`.
- **Section `choices`** (ajout au rapport v1, `qualification.evidence.choices`) : `qualified` (sortes dont tous les cas réussissent à tous les essais), `per_kind`, `per_case` (réussites, réponses valides, médiane), `rows` (une ligne par essai : statut `confirmed`, `unexpected_choice` ou `no_choice`, option, code, latence), `first_response_seconds` et `subsequent_response_median_seconds` (le premier essai inclut le chargement des poids), `valid_structured_responses` / `total_responses`, `identity`, `settings`, `prompt_digest`, `basis: isolated_simulation_with_weights`. Un profil sans cette section reste lisible et ne qualifie aucune sorte.
- **Manageuse.** `recommended_granularity.choice_kinds` liste les sortes qualifiées, et seulement si la mesure d’action est courante et si la section a été mesurée avec les mêmes poids, réglages et consignes de choix ; `choice_basis` vaut `isolated_simulation_with_weights` ou `no_current_measurement`. Ce sont des mesures en simulation, pas en jeu.
- **Branchement dans les sous-missions (lot 2, simulation seulement).** `delegate` ne lit rien et n’appelle pas le modèle : `ManagedSession.agent` (le même agent que celui des actions locales, chargé par `--agent-config` / `--profile`) est enveloppé dans un `goals.AgentChoiceDecider` que `GoalRun` reçoit avec l’`objective` du `delegate`. Au premier moment de choix, la phase `choose` lit `agent.profile_report()` (identité du modèle relue, 5 s au plus) et n’interroge le modèle que pour une sorte de `choice_kinds` ; les sortes non qualifiées, l’absence d’agent, `no_choice` (`timeout`, `service_error`, `invalid_response`) et toute option hors liste gardent `blocked` / `choice_unqualified` avec `evidence.choice_basis`. **Bornes** : un appel est un pas sans entrée, le serveur à un seul fil ne sert aucune requête pendant sa durée ; délai = `min(choice_timeout_seconds ou timeout_seconds du profil, 20 s, budget restant du but)`. 20 s vaut plus de trois fois le premier appel mesuré (3 à 6 s, chargement des poids compris) et borne l’attente de `request_status`, `request_cancel` et de F8 ; arrêt d’urgence et budget sont vérifiés avant et après l’appel, une réponse reçue après un arrêt n’est pas appliquée. Le temps du choix compte dans le budget du but et `delegate` annonce 30 s de plus (`choice_seconds`). L’option choisie contraint ensuite la planification du code (`variant` : nomenclature et `prefer` des `craft` ; `fuel` : combustible et quantité du plan ; `sleep` : arrêt `sleep_chosen`, la sous-mission ne dort pas elle-même), et l’exécution repasse par les capacités et validations existantes. Niveau de preuve : simulation (faux agent), pas de mesure avec les vrais poids dans une sous-mission.
- **Première mesure (17 décembre 2026).** `qwen3.5:9b`, profil `gpu-standard`, Ollama 0.40.21, RTX 4090, Minecraft fermé, deux essais par cas : 18 réponses structurées valides sur 18, 13 choix attendus, **aucune sorte qualifiée**. Sans préférence, 6 sur 6. Avec une préférence explicite, 7 sur 12 : `fuel` 2 sur 4 (charbon de bois choisi au lieu des bûches ou du charbon), `variant` 3 sur 4 (bouleau au lieu de l’épicéa absent du stock), `sleep_or_continue` 2 sur 4 (« Ne dors pas » ignoré aux deux essais). Latence médiane par cas de 0,37 à 0,80 s, 5,9 s pour le premier appel (chargement). Le modèle respecte mal une consigne explicite qui contredit les données des options.
- **Deuxième mesure (17 décembre 2026, mêmes poids et matériel, trois essais par cas).** Consigne de choix révisée : la préférence ou l’interdiction du joueur prime sur les données des options, « garder » veut dire ne pas choisir, « ne dors pas » veut dire continuer, et le schéma place `reason` avant `option` pour que le modèle énonce la préférence avant de choisir. La sonde `variant_spruce_preferred` a désormais l’épicéa en stock. Résultat : 27 réponses valides sur 27, 25 choix attendus, **`variant` et `sleep_or_continue` qualifiés**. `fuel` reste non qualifié : « Brûle le charbon » obtient le charbon de bois 2 fois sur 3. Premier appel 3,1 s, médiane suivante 0,49 s.

## Mesures du 11 décembre 2026

Deux essais par cas dans le simulateur avec les poids locaux, Ollama 0.40.21 et une RTX 4090, en contexte de 4 096 jetons. Minecraft était fermé. Le premier essai de chaque profil comprenait le chargement du modèle. La médiane porte sur les quinze réponses suivantes.

| Profil | Sorties structurées | Cas réussis aux deux essais | Premier essai | Médiane des suivants | VRAM rapportée |
| --- | ---: | ---: | ---: | ---: | ---: |
| `gpu-limite` | 16/16 | 6/8 | 71,38 s | 0,48 s | 2,93 Gio |
| `gpu-standard` | 16/16 | 8/8 | 68,55 s | 0,69 s | 5,22 Gio |

Le 4B a échoué aux cas de fermeture du coffre à la nuit et de sommeil. Le 9B a confirmé les huit cas bornés. Le profil actif de cette machine est `gpu-standard`. Les profils `cpu` et `gpu-plus` conservent leurs estimations.

Dans le benchmark qui laisse au modèle le choix des actions sur toute la mission fictive, les deux profils ont épuisé un budget de 40 décisions sans transfert. Le 4B a répété des visées et le 9B des pas refusés après deux déplacements confirmés. La politique de référence a validé le scénario, y compris le sommeil, en 17 actions.

Le parcours JSON avec le 9B a chargé le profil mesuré et délégué une visée avec critère explicite. La répétition du même identifiant a renvoyé le résultat enregistré. Le moteur a ensuite confirmé les cinq lingots pris et déposés dans la mission fictive avec un reliquat nul. La simulation vérifie la chaîne de contrôle. Les mesures de cohabitation avec un client Minecraft lancé restent à effectuer.
