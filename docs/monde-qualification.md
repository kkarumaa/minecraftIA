# Monde de qualification de référence

Toutes les qualifications en jeu sur client vanilla utilisent **un seul monde figé**, restauré avant chaque essai. On ne crée pas de nouveau monde à chaque test.

## Identité

| Élément | Valeur |
| --- | --- |
| Instance | Application FTB, instance « Minecraft 1.20.6 » (vanilla, sans chargeur de mods) |
| Dossier de l’instance | `%LOCALAPPDATA%\.ftba\instances\minecraft 1206` |
| Nom du monde (et du dossier `saves`) | `MinecraftIA-Qualification` |
| Mode de jeu | Survie |
| Difficulté | Paisible |
| Commandes | Autorisées (préparation du décor par l’opérateur uniquement) |
| Type de monde | Superflat (préréglage par défaut) |
| Graine | `minecraftia` |
| Structures | Désactivées ; coffre bonus désactivé |
| Règles de jeu | Par défaut (cycle jour/nuit actif, nécessaire aux essais de sommeil) |
| Créé le | 2026-12-11 |

Le moteur et les capacités ne doivent **jamais** utiliser les commandes : elles servent seulement à l’opérateur pour installer le décor (coffres, lit) ou remettre l’heure. Une capacité qualifiée ici doit rester valable sur un monde ou un serveur sans commandes.

## Copie de référence

L’état initial figé est conservé dans `worlds/MinecraftIA-Qualification/` à la racine du dépôt (dossier ignoré par git, environ 10 Mo). Ne jamais jouer dans cette copie.

Quand un décor de test stable sera installé (coffres, lit, zone balisée), le faire évoluer volontairement : quitter le monde, recopier le dossier vers la référence, et consigner le changement dans le [journal de pilotage](pilotage/journal.md).

Le 2026-12-12, un coffre simple, un coffre double et un lit rouge ont été installés et enregistrés dans la sauvegarde de l’instance FTB. Le passage de cette sauvegarde en référence attend l’accord du joueur. Conserver cette sauvegarde jusqu’au gel, car restaurer la référence actuelle remettrait le décor dans son état initial.

## Restaurer avant un essai

Minecraft doit être fermé ou revenu au menu titre (monde quitté).

```powershell
$saves = Join-Path $env:LOCALAPPDATA '.ftba\instances\minecraft 1206\saves'
$world = Join-Path $saves 'MinecraftIA-Qualification'
if (Test-Path -LiteralPath $world) { Remove-Item -LiteralPath $world -Recurse -Force }
Copy-Item -LiteralPath .\worlds\MinecraftIA-Qualification -Destination $saves -Recurse
```

Ce script remplace uniquement le monde `MinecraftIA-Qualification` ; ne pas l’adapter pour viser un autre monde du joueur.

## Réglages du client relevés à la création

Relevés dans `options.txt` de l’instance le 2026-12-11, avant tout réglage pour MinecraftIA :

- Langue `en_us`, interface en échelle automatique, mode fenêtré.
- `rawMouseInput:true` et `pauseOnLostFocus:true`.
- Raccourcis par défaut (Avancer sur la touche physique W, soit **Z** sur le clavier AZERTY de la machine ; Attaquer sur clic gauche).

L’outil doit s’adapter à ces réglages plutôt que les faire modifier (voir [AGENTS.md](../AGENTS.md#indépendance-vis-à-vis-du-client-et-du-serveur)). Les qualifier tels quels ; le contrôleur actuel ne le permet pas encore (voir la dette dans l’[état du projet](pilotage/etat.md)).

Ces réglages appartiennent au client, pas au monde : ils ne sont pas restaurés par la copie de référence.
