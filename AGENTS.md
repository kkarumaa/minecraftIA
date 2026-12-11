# Guide de travail pour les agents MinecraftIA

Ces règles s’appliquent à l’ensemble du dépôt, y compris aux tâches déléguées. MinecraftIA est un moteur de missions généraliste. Chaque demande du joueur définit son propre objectif et les autorisations de sa session. Les scénarios dans [tasks/](tasks/) servent de spécifications pour les missions concernées. Avant une modification, lire le [README](README.md), puis les fichiers et tests concernés. Pour les choix liés à Windows et à Minecraft, consulter le [guide technique](docs/control-windows.md).

## Architecture et évolutions

- Garder séparés la capture, la lecture de l’état, les règles de navigation et d’interaction, l’exécution des entrées et l’orchestration de la session.
- Placer la logique indépendante du système dans `src/minecraftia/`, les adaptateurs de plateforme dans `runtime/`, le point d’entrée CLI dans `scripts/mc.py` et les tests dans `tests/`.
- Faire transiter les actions par le même circuit de validation, quelle que soit leur origine. Rendre les règles testables avec des observations et des entrées simulées.
- Exprimer les objectifs de mission avec des critères que le moteur peut vérifier. Pour chaque capacité, décrire les préconditions, l’effet observable et ce que le backend a effectivement qualifié. Associer les résultats et les observations au monde, à la dimension et à la session.
- Préserver les usages existants, les formats de configuration et la lecture des données antérieures. Documenter les changements de comportement et, si nécessaire, la migration.
- Le projet cible actuellement Python 3.12 sous Windows et Minecraft Java. Un autre backend, l’OCR ou une télémétrie Forge peuvent faire évoluer le projet. Qualifier leurs capacités sur la version réellement utilisée et préserver les vérifications de la session. Pour toute nouvelle dépendance, vérifier sa provenance, son utilité et les autorisations applicables avant installation ou exécution.

## Invariants d’une action en jeu

1. Partir d’une observation récente associée à la bonne fenêtre, à la bonne session et au bon contexte de jeu. Valider les préconditions de l’action, dont la position, la vue et la cible quand elles sont nécessaires.
2. Exécuter une seule action bornée. Surveiller le focus, le délai et l’arrêt d’urgence. Tenter de relâcher toutes les entrées acquises, y compris après un échec partiel.
3. Obtenir une observation distincte et vérifier l’effet attendu avant d’enchaîner. Un compte d’événements Win32 indique leur insertion, tandis que le résultat doit être confirmé par l’état du jeu.
4. En cas d’état illisible, périmé, incohérent ou d’effet ambigu, suspendre les actions et demander une nouvelle observation. Une reprise conserve les limites de la session et tient compte de l’effet possible de la dernière action.

Pour la collecte dans la base, conserver le point de départ, le rayon maximal de 20 blocs, le périmètre intérieur autorisé et une marge de mouvement. Préserver l’interdiction de casser des blocs et la priorité au sommeil dès la nuit. Vérifier la cible et l’interface avant un clic, puis le résultat du transfert ou du coucher. Décrire toute garantie en fonction des mesures réellement disponibles et de la qualification effectuée.

## Tests et données de travail

- Développer et tester avec des entrées simulées, des captures de test ou une fenêtre témoin. Pour qualifier une action dans Minecraft, utiliser une instance et un monde isolés. Toute manipulation du monde réel demande l’autorisation explicite prévue par la mission.
- Couvrir les erreurs introduites ou corrigées, notamment les observations invalides, les limites spatiales, les résultats inattendus, l’arrêt, la perte de focus et le relâchement après échec.
- Garder les coordonnées réelles, les captures de session et les journaux dans les emplacements locaux ignorés. Utiliser des exemples fictifs ou des données de test dédiées dans les fichiers partagés.
- Vérifier depuis la racine du projet. Si une vérification dépend d’une fenêtre interactive, d’un modpack ou d’un accès indisponible, signaler ce blocage et les contrôles effectivement réalisés.

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -m compileall -q runtime scripts src tests
& .\.venv\Scripts\python.exe -m pip check
```

## Délégation et livraison

- Quand la délégation est autorisée, donner à chaque agent un objectif, un livrable, les fichiers qu’il peut modifier, les limites d’action et les vérifications attendues. Répartir les écritures pour éviter les modifications concurrentes sur les mêmes fichiers et s’accorder sur les interfaces partagées avant de les changer.
- Chaque agent relit ses changements et transmet les chemins modifiés, les décisions qui touchent les autres composants, les commandes exécutées avec leurs résultats et les cas qui restent à vérifier.
- L’agent chargé de l’intégration vérifie le parcours complet depuis l’entrée publique et résout les divergences. Mettre à jour le README si l’installation, la configuration, les commandes, les garde-fous ou la procédure de qualification changent. Réserver ce guide aux règles durables et les comptes rendus de mission aux livrables de la tâche.
