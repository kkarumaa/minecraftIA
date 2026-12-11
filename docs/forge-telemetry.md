# Télémétrie Forge (facultative)

> Ce module date de la première version du projet. MinecraftIA doit fonctionner sur tout client Java sans mod ; ce backend sert uniquement de référence de qualification sur une instance Direwolf20 et aucune capacité ne doit l’exiger.

Le module cible **FTB Presents Direwolf20 1.20 v1.17.1**, avec **Minecraft Java 1.20.1 et Forge 47.4.16**, versions relevées dans le manifeste FTB installé. Il publie un fichier local en lecture seule pour MinecraftIA. Le catalogue des actions de ce backend est vide.

## Construire et lire

Depuis la racine, avec Gradle 8 et un JDK 17 accessibles localement, lancez la compilation et le réobfuscage. ForgeGradle 6.0.49 et les mappings officiels Minecraft 1.20.1 sont épinglés dans le projet. [ForgeGradle 6](https://docs.minecraftforge.net/en/fg-6.x/), [Versions ForgeGradle](https://files.minecraftforge.net/net/minecraftforge/gradle/ForgeGradle/index.html), [Guide Forge 1.20.1](https://docs.minecraftforge.net/en/1.20.1/gettingstarted/).

```powershell
gradle -p .\forge build
```

Le JAR attendu est `forge/build/libs/minecraftia-telemetry-0.1.0.jar`. Placez-le dans `mods` d’une instance **isolée** du modpack exact et ouvrez un monde de test neuf. Une fois le joueur connecté, le module remplace atomiquement `config/minecraftia/observation.json` dans cette instance. Utilisez un répertoire d’instance distinct pour chaque client. Le fichier contient les coordonnées et inventaires de la session et doit rester local.

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
$telemetry = 'C:\MinecraftTest\Direwolf20\config\minecraftia\observation.json'
'{"version":1,"id":1,"op":"capabilities"}','{"version":1,"id":2,"op":"state"}' |
    & $python .\scripts\mc.py json --telemetry $telemetry
& $python -m unittest discover -s tests -p test_forge_observation.py -v
```

Pour sélectionner une connexion précise, ajoutez `--session-id` avec le UUID `session_id` du fichier. Sinon le premier instantané complet et frais fixe cette valeur pour la durée du processus. Un changement de monde, de dimension ou de joueur local réinitialise l’identité. Le lecteur rejette les fichiers périmés, invalides, mutés pour le même tick ou produits par une autre connexion. La durée maximale par défaut est 1,5 s sur la même machine.

## Champs et limites

| Champ | Mesure |
| --- | --- |
| `session_id`, `tick`, `captured_unix_ms` | Identifiant de connexion locale, compteur de ticks du client et heure de capture. |
| `dimension`, `game_tick`, `day_tick`, `phase` | Dimension courante, tick du monde et heure de son cycle. La phase provient des indicateurs de jour et de nuit du client. Elle vaut `inconnue` lorsqu’ils sont tous les deux inactifs. |
| `position`, `angles`, `stationary` | Coordonnées, angles et immobilité observée sur deux positions de tick, avec le joueur au sol. |
| `screen`, `target`, `target_type` | Jeu, coffre générique, sommeil ou autre interface. Bloc visé et type reconnu en vue de jeu. |
| `window`, `size`, `focused` | Handle GLFW propre au processus, taille du framebuffer et état de focus du client. |
| `menu_id`, `menu_revision`, `chest_slots` | Identité du menu, révision et contenu reçu par le client. Les emplacements restent inconnus avant la première révision non nulle. |
| `open_chest` | Position d’un coffre simple reconnu grâce au conteneur effectivement ouvert sur le serveur intégré. L’identité reste inconnue pour un double coffre, un coffre moddé ou un serveur distant. |
| `player_slots`, `empty_hands`, `cursor_empty` | Les 36 cases de l’inventaire principal, suivies séparément des indicateurs des mains et du curseur. Une pile est représentée par son identifiant et sa quantité. |

Le producteur lit les données en fin de tick client. Pour l’identité du coffre intégré, l’événement d’ouverture partage uniquement le serveur, le joueur, la dimension, l’identifiant du menu et la position du bloc associé au conteneur. L’événement de fermeture invalide cette association. Le contenu publié provient du menu client synchronisé. [Événements Forge](https://docs.minecraftforge.net/en/1.20.1/misc/keymappings/), [Événement d’ouverture sur le serveur](https://raw.githubusercontent.com/MinecraftForge/MinecraftForge/1.20.1/patches/minecraft/net/minecraft/server/level/ServerPlayer.java.patch), [ChestMenu 1.20.1](https://mappings.dev/1.20.1/net/minecraft/world/inventory/ChestMenu.html).

## Qualification sur deux coffres

1. Dans le monde isolé, placez deux coffres simples et un lit dans une zone dégagée. Relevez les coordonnées fictives et démarrez la lecture JSON. Comparez dimension, position et angles avec F3. Visez chacun des blocs sans l’ouvrir, puis vérifiez la cible.
2. Ouvrez puis fermez chaque coffre à la main. Vérifiez le changement d’écran, la correspondance de `open_chest` avec le coffre réellement ouvert et la cohérence des emplacements. Répétez les ouvertures et testez l’identité inconnue pour un coffre non pris en charge.
3. Déplacez manuellement une quantité connue du premier coffre vers l’inventaire puis le second coffre. Comparez les quantités dans les instantanés observés après synchronisation. Vérifiez un changement de phase, la perte de focus et la déconnexion. Ouvrez ensuite une nouvelle connexion et vérifiez que le lecteur précédent refuse de suivre le nouvel identifiant.

La qualification Python lit des instantanés fictifs et couvre la fraîcheur, les retours de tick, les changements de connexion, les emplacements et l’identité inconnue. Avec un fichier fictif frais, la CLI JSON a renvoyé un catalogue vide, l’état du coffre et un refus d’action. Les sources Java ont compilé avec `javac --release 17` et les bibliothèques Minecraft 1.20.1 et Forge 47.4.16 du cache FTB, remappées avec les noms officiels. Le build ForgeGradle, le lancement du JAR, la publication atomique sous Windows et les observations du scénario à deux coffres restent à vérifier.
