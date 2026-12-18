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

La référence figée est conservée dans `worlds/MinecraftIA-Qualification/` à la racine du dépôt, dans un dossier ignoré par Git. Les essais se font sur la copie restaurée dans l’instance FTB.

Le 2026-12-12, la sauvegarde décorée avec un coffre simple, un coffre double et un lit rouge est devenue la référence avec l’accord du joueur. L’ancienne référence est conservée à part sous `worlds/`.

Pour faire évoluer la référence, quitter le monde après enregistrement et obtenir l’accord du joueur. Copier la sauvegarde en excluant le verrou d’exécution `session.lock`, vérifier la copie et consigner le changement dans le [journal de pilotage](pilotage/journal.md).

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

## Monde de qualification moddé

Pour qualifier le client moddé, un second monde figé suit les mêmes règles (restauré avant chaque essai, commandes réservées à l’opérateur, aucun autre monde de l’instance touché).

| Élément | Valeur |
| --- | --- |
| Instance | Application FTB, instance « Minecraft 1.20.1 » composée par le joueur : Forge 47.4.16, Create 6.0.8, Create Crafts & Additions 1.3.3, Mekanism et Mekanism Generators 10.4.16.80 |
| Dossier de l’instance | `%LOCALAPPDATA%\.ftba\instances\minecraft 1201(2)` (le nom affiché est partagé avec une autre instance : se fier au chargeur et aux mods) |
| Nom du monde (et du dossier `saves`) | `MinecraftIA-Qualification-Mods` |
| Réglages du monde | Identiques au monde vanilla : Survie, Paisible, commandes autorisées, Superflat par défaut, graine `minecraftia`, structures et coffre bonus désactivés |
| Créé le | 2026-12-14, avec l’accord du joueur |
| Référence | `worlds/MinecraftIA-Qualification-Mods/` (ignoré par Git), copiée sans `session.lock` et vérifiée par empreintes SHA-256 |

Au premier lancement, l’écran d’accueil (narrateur, accessibilité) a été fermé par « Continue » sans changer aucun réglage. L’outil de restauration de l’opérateur (`captures/requalification-2/restaurer.py`, hors Git) vise ce monde avec `--monde MinecraftIA-Qualification-Mods` ; il n’accepte que les mondes de qualification décrits ici, chacun dans son instance. Il vérifie que Minecraft est fermé par ses fenêtres de jeu et que `session.lock` est libre, sans jamais lire la ligne de commande des processus, qui contient le jeton d’accès du compte.

## Monde de qualification naturel

Pour les essais qui exigent un terrain naturel et une difficulté hors Paisible (déplacement sur relief, [procédure 10.101](execution-ecran.md#10101-procédure-dessai-en-jeu-du-déplacement-sur-terrain-naturel-à-jouer-sur-main) ; [survie](monde-survie.md#procédure-dessai-en-jeu-à-jouer-sur-main) ; [constructions](monde-construire.md)), un troisième monde figé suit les mêmes règles que les deux autres (restauré avant chaque essai, commandes réservées à l’opérateur, aucun autre monde de l’instance touché).

| Élément | Valeur |
| --- | --- |
| Instance | Application FTB, instance « Minecraft 1.20.6 » (vanilla), la même que le monde plat |
| Nom du monde (et du dossier `saves`) | `MinecraftIA-Qualification-Nature` (le champ de nom du jeu est limité à 32 caractères) |
| Mode de jeu | Survie |
| Difficulté | **Facile** |
| Commandes | Autorisées (préparation par l’opérateur uniquement) |
| Type de monde | Par défaut (génération naturelle) |
| Graine | `minecraftia` |
| Structures | Désactivées ; coffre bonus désactivé |
| Règles de jeu | Par défaut, sauf `spawnRadius` à 0 (réapparition exacte) |
| Point d’apparition | Déplacé par l’opérateur (`/setworldspawn`) sur une berge de rivière : eau, sapins à tronc simple et berges en gradins à quelques blocs ; le joueur y est enregistré, heure 1000, inventaire vide, santé et faim pleines |
| Créé le | 2026-12-18, avec l’accord du joueur (réponse à QS1 et à la question du relief) |
| Référence | `worlds/MinecraftIA-Qualification-Nature/` (ignoré par Git), copiée sans `session.lock` ; restauration vérifiée par empreintes SHA-256 (IDENTIQUE) |

Les coordonnées du point d’apparition et des sites repérés restent hors du dépôt, dans `captures/monde-nature/reperes.md` (ignoré). Les sites propres à un essai (pente, chute, enclos, coffre de vivres) se repèrent ou se posent à la préparation de cet essai ; une référence ainsi décorée ne remplace l’actuelle qu’avec l’accord du joueur, comme pour le monde plat. Restauration : `restaurer.py --monde MinecraftIA-Qualification-Nature`.
