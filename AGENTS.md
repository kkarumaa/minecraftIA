# Guide de travail pour les agents MinecraftIA

Ces règles s’appliquent à l’ensemble du dépôt, y compris aux tâches déléguées, quel que soit l’outil qui les lit (Codex, Claude Code via [CLAUDE.md](CLAUDE.md) ou un autre agent). Avant une modification, lire le [README](README.md), puis les fichiers et tests concernés. Pour les choix liés à Windows et à Minecraft, consulter le [guide technique](docs/control-windows.md).

## Finalité du produit

MinecraftIA est un moteur de missions généraliste pour Minecraft. Le joueur confie une mission en langage naturel à une **IA manageuse externe** qui la traduit en objectifs vérifiables, consulte le catalogue des capacités, les autorisations de la session, le profil du modèle local, la mémoire du monde et l’état courant, puis délègue des sous-missions bornées à un **agent local** et révise le plan jusqu’à l’accomplissement vérifié ou à un blocage identifié.

Chaque demande du joueur définit son propre objectif et les autorisations de sa session. Les scénarios dans [tasks/](tasks/) servent de spécifications pour les missions concernées. Ne pas inventer de scénarios de jeu ni de nouveaux objectifs produit : dériver les critères d’acceptation des demandes réelles du joueur et des spécifications approuvées.

## Indépendance vis-à-vis du client et du serveur

Exigence produit : le système doit fonctionner sur **n’importe quel client Minecraft Java**, vanilla ou moddé, en monde solo comme sur un serveur.

- Le chemin principal d’observation et d’exécution ne dépend d’aucun mod, plugin serveur, datapack, commande de triche ni droit d’opérateur. Il s’appuie sur ce que le client affiche à l’écran et sur les entrées clavier et souris du système d’exploitation.
- Un backend instrumenté (comme l’adaptateur Forge de [forge/](forge/)) reste facultatif : il peut accélérer la qualification ou enrichir les preuves sur une instance donnée, mais aucune capacité ni mission ne doit l’exiger pour être disponible ailleurs. Ne pas proposer d’installer un mod comme solution à une exigence du produit.
- Ne pas coder en dur un modpack, un titre de fenêtre, une version de jeu, une disposition d’interface ou un pack de ressources. Détecter le contexte, le rendre configurable et qualifier chaque variante réellement utilisée.
- S’adapter aux réglages du client sans les modifier ni demander au joueur de les modifier : raccourcis effectifs, disposition du clavier (AZERTY, QWERTY…), pause à la perte de focus, entrée brute de la souris, sensibilité. Les détecter (par exemple depuis le fichier d’options de l’instance) ou les rendre configurables, et qualifier le comportement avec les réglages réellement présents.
- Sur un serveur, tenir compte des informations que le client peut ne pas afficher (par exemple `reducedDebugInfo`), de la latence, des autres joueurs et des règles du serveur. Le catalogue actif se réduit alors aux capacités dont les préconditions et les effets restent observables, et la manageuse est informée du motif.

## Architecture et évolutions

- Garder séparés la capture, la lecture de l’état, les règles de navigation et d’interaction, l’exécution des entrées, la mémoire du monde, l’inférence locale et l’orchestration de la session et des missions.
- Placer la logique indépendante du système dans `src/minecraftia/`, les adaptateurs de plateforme dans `runtime/`, le point d’entrée CLI dans `scripts/mc.py`, l’adaptateur facultatif Forge dans `forge/` et les tests dans `tests/`.
- Faire transiter les actions par le même circuit de validation, quelle que soit leur origine : manageuse, agent local ou mode assisté. Rendre les règles testables avec des observations et des entrées simulées.
- Exprimer les objectifs de mission avec des critères que le moteur peut vérifier. Pour chaque capacité, décrire les paramètres, les préconditions, les limites, l’effet attendu, les observations qui le prouvent, la réconciliation en cas d’incertitude et ce que chaque backend a effectivement qualifié. Associer les résultats et les observations au monde, à la dimension et à la session.
- Le code prend en charge les calculs, les comparaisons d’inventaire et les décisions déterministes lorsqu’il dispose des données nécessaires. Le modèle local reçoit des sous-missions dimensionnées selon son profil mesuré.
- Le moteur d’inférence et le modèle local sont interchangeables. Les poids restent hors du dépôt. Distinguer dans les profils les mesures réelles des estimations.
- Préserver les usages existants, les formats de configuration, les données de mémoire et le protocole JSON/MCP v1. Documenter les changements de comportement et, si nécessaire, fournir une migration vérifiée.
- Le projet cible actuellement Python 3.12 sous Windows et Minecraft Java. Une dépendance reconnue et fiable dans la communauté Python (largement utilisée, maintenue, licence libre compatible, publiée sur PyPI par son projet officiel) peut être ajoutée sans accord préalable : l’épingler dans `requirements.txt` ou `requirements-dev.txt`, et signaler dans le compte rendu sa provenance, son utilité et l’alternative écartée. Toute autre dépendance, ainsi que tout modèle, poids ou binaire téléchargé (OCR, vision, inférence), se discute avec le joueur avant installation ou exécution : présenter sa provenance, son utilité, ses alternatives et les autorisations applicables. Dans les deux cas, qualifier ses capacités sur la version réellement utilisée.

## Invariants d’une action en jeu

1. Partir d’une observation récente associée à la bonne fenêtre, à la bonne session et au bon contexte de jeu. Valider les préconditions de l’action, dont la position, la vue et la cible quand elles sont nécessaires.
2. Exécuter une seule action bornée. Surveiller le focus, le délai et l’arrêt d’urgence. Tenter de relâcher toutes les entrées acquises, y compris après un échec partiel.
3. Obtenir une observation distincte et vérifier l’effet attendu avant d’enchaîner. Un compte d’événements Win32 indique leur insertion, tandis que le résultat doit être confirmé par l’état du jeu.
4. En cas d’état illisible, périmé, incohérent ou d’effet ambigu, suspendre les actions et demander une nouvelle observation. Une reprise conserve les limites de la session et tient compte de l’effet possible de la dernière action, sans dupliquer un effet déjà produit.

La mémoire du monde sert à planifier. Une action qui modifie le monde repose toujours sur les observations exigées par le moteur, jamais sur la seule mémoire. Les contraintes propres à une mission (zone, rayon, blocs interdits, sommeil) figurent dans sa spécification, par exemple [la collecte de la ferme à fer](tasks/collect_iron_farm_materials.md), et sont appliquées par la configuration de session. Décrire toute garantie en fonction des mesures réellement disponibles et de la qualification effectuée.

## Tests, mondes et données de travail

- Développer et tester avec des entrées simulées, des captures de test ou une fenêtre témoin.
- Pour qualifier une action dans Minecraft, utiliser une instance et un monde isolés. L’instance de référence est l’instance **vanilla** de l’application FTB du joueur, avec le monde figé **`MinecraftIA-Qualification`** (Paisible), restauré depuis sa copie de référence avant chaque essai : voir [le monde de qualification](docs/monde-qualification.md). Ne pas créer un nouveau monde à chaque test, et ne jamais ouvrir ni modifier un autre monde du joueur sans son autorisation explicite pour la mission.
- Qualifier séparément les variantes ciblées (vanilla, moddé, serveur) au fur et à mesure qu’elles sont disponibles, et indiquer pour chaque résultat la version, le chargeur et le mode (solo ou serveur) utilisés.
- Couvrir les erreurs introduites ou corrigées, notamment les observations invalides ou masquées, les limites spatiales, les résultats inattendus, l’arrêt, la perte de focus et le relâchement après échec.
- Garder les coordonnées réelles, les captures de session, les journaux, la mémoire SQLite et les profils locaux dans les emplacements ignorés (`captures/`, `reports/`, `config.local.json`). Utiliser des exemples fictifs ou des données de test dédiées dans les fichiers partagés.
- Distinguer dans les comptes rendus les résultats obtenus en simulation, avec les poids d’un modèle local et dans Minecraft.
- Vérifier depuis la racine du projet, avec les outils de développement de `requirements-dev.txt` installés. `ruff check` doit être propre sur les fichiers modifiés ; corriger les constats ou justifier une exception par un `# noqa: CODE` commenté, sans élargir la configuration de `pyproject.toml` sans accord. Si une vérification dépend d’une fenêtre interactive, d’une instance, d’un serveur ou d’un accès indisponible, signaler ce blocage et les contrôles effectivement réalisés.

```powershell
& .\.venv\Scripts\python.exe -m ruff check runtime scripts src tests
& .\.venv\Scripts\python.exe -m pytest
& .\.venv\Scripts\python.exe -m compileall -q runtime scripts src tests
& .\.venv\Scripts\python.exe -m pip check
```

## Reprise et passation entre chefs de projet

Plusieurs chefs de projet (humains ou agents) peuvent se succéder sur le développement, l’un après l’autre. La continuité repose sur [docs/pilotage/](docs/pilotage/).

- **En début de session**, lire le [point de reprise](docs/pilotage/reprise.md), [l’état du projet](docs/pilotage/etat.md) puis les dernières entrées du [journal](docs/pilotage/journal.md), et vérifier qu’ils concordent avec `git log` et `git status`. Signaler et corriger tout écart avant de commencer.
- **En fin de session**, ou avant de rendre la main, mettre à jour `reprise.md` s’il n’est plus exact, `etat.md` (statuts des exigences, prochaines étapes, décisions, dette, blocages, dernière vérification) et ajouter en tête du journal une entrée selon le modèle fourni. Les commiter avec le travail de la session.
- La « dernière vérification » d’`etat.md` cite le commit sur lequel les vérifications ont été lancées et leur résultat. `etat.md` ne peut pas citer le commit qui l’enregistre : sa propre version se lit avec `git log -1 -- docs/pilotage/etat.md`, et c’est elle qu’on compare au journal et à `git log`.
- Une session interrompue laisse au minimum une entrée de journal décrivant le travail en cours, non commité ou inachevé.
- Ces fichiers sont partagés : n’y consigner ni coordonnées réelles, ni captures, ni données personnelles.

## Délégation et livraison

- La création de sous-agents de développement est autorisée pour ce dépôt. Choisir pour chaque chantier le modèle et l’effort adaptés ; ces choix sont indépendants du modèle local installé chez le joueur.
- Donner à chaque agent une consigne selon le [modèle de délégation](docs/pilotage/delegation.md) : objectif, livrable, fichiers qu’il peut modifier, interfaces à respecter, limites d’action et vérifications attendues. Répartir les écritures pour éviter les modifications concurrentes sur les mêmes fichiers et stabiliser les interfaces partagées avant de les changer.
- Chaque agent relit ses changements et rend un compte rendu selon le même modèle : chemins modifiés, décisions qui touchent les autres composants, commandes exécutées avec leurs résultats, écarts à la consigne et cas qui restent à vérifier.
- L’agent chargé de l’intégration vérifie le parcours complet depuis l’entrée publique (installation, connexion de la manageuse, mission jusqu’au résultat) et résout les divergences.
- Solliciter le joueur pour les décisions de produit, les actions irréversibles et les autorisations manquantes. Le joueur est ingénieur de développement : discuter aussi avec lui des modifications techniques importantes avant de les engager, comme une dépendance peu répandue (voir la section Architecture), un changement d’architecture entre composants, ou une évolution du protocole, des formats de configuration ou de la mémoire. Prendre en charge les décisions techniques courantes.
- Mettre à jour le README si l’installation, la configuration, les commandes, les garde-fous ou la procédure de qualification changent. Réserver ce guide aux règles durables et les comptes rendus de mission aux livrables de la tâche.
