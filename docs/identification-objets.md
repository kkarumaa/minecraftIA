# Identification des objets à l'écran — proposition de conception

**Statut : proposition, en attente de validation du joueur.** Aucun code n'est écrit, aucune entrée n'a été émise, Minecraft n'a pas été lancé pour ce document. Il prolonge [observation-ecran.md](observation-ecran.md) (lot L5, décision Q1) et [execution-ecran.md](execution-ecran.md) (sections 10.15 à 10.18) et prépare la levée du blocage de l'exigence E6 relevé dans [etat.md](pilotage/etat.md). Date : 2026-12-13, base `9cbdb90`.

Principe directeur : **une pile n'a un identifiant que si deux choses concordent : ce que l'écran montre et ce que les ressources du client prédisent** (ou ce que l'infobulle nomme). Tout doute laisse la pile anonyme (vignette et quantité) et le moteur refuse l'action qui en dépend. Rien ne s'installe, rien ne s'écrit dans l'instance du joueur, rien ne suppose un mod ([AGENTS.md](../AGENTS.md#indépendance-vis-à-vis-du-client-et-du-serveur)).

Légende : **[mesuré hors jeu]** calculé sur les fichiers réels de l'instance FTB vanilla 1.20.6 ou rejoué sur des captures existantes, sans entrée ni Minecraft ; **[mesuré en direct]** relevé d'un essai en jeu des sections 10.x ; **[estimé]** déduit du code ; **[à qualifier]** non vérifié, à confirmer en jeu avant d'être codé.

## 1. Problème et exigences

### 1.1 Constat

Le premier essai de `json --screen` (section 10.18 d'execution-ecran.md) a prouvé l'ouverture du coffre et le stationnement interne, puis a **refusé `transfer_exact` de `minecraft:coal` × 16 avant toute entrée** : les 16 charbons sont lus comme pile anonyme (vignette et quantité) alors que le catalogue exige un identifiant d'objet. Le clic gardé, lui, est qualifié en direct sur pile anonyme (10.16). Le blocage est donc l'identification, pas l'exécution.

### 1.2 Exigences retenues

1. Aucun mod, plugin, commande ni droit d'opérateur : seulement les pixels du client et ses fichiers lus **en lecture seule** (décisions Q1 et Q2).
2. Tout client Java : vanilla, moddé, packs de ressources, solo ou serveur. Aucun pack, titre, version ni disposition codé en dur ; contexte détecté ou configurable, variante qualifiée avant d'être annoncée.
3. Pas d'OCR, numpy seulement (Q1). Aucune dépendance nouvelle dans cette proposition.
4. Jamais de devinette : une identification est **déterministe, reproductible et explicable** (source, tolérance, concurrents écartés), sinon inconnue.
5. Même circuit de validation pour toutes les origines ; les piles identifiées entrent dans `Observation` comme aujourd'hui (`(objet, quantité)`), sans changer le protocole v1.
6. Les ressources de Mojang ou des packs ne sont jamais versionnées : les gabarits et caches se construisent localement sous `reports/` (ignoré).

## 2. État actuel du code

| Brique | Ce qu'elle fait | Référence |
| --- | --- | --- |
| Vignette de case | Empreinte SHA-256 tronquée de l'intérieur 16 × 16 px GUI ; sert de preuve visuelle pour les piles **anonymes** (clic gardé, E6.4/E6.5) mais n'identifie rien | [screen_menus.py:416-427](../src/minecraftia/screen_menus.py), [screen_actions.py:489-504](../src/minecraftia/screen_actions.py) |
| Lecteur nul | Par défaut, tout objet est inconnu (`UNREADABLE`, « aucun lecteur d'icônes ») | [screen_menus.py:183](../src/minecraftia/screen_menus.py) |
| Appel du lecteur | `icons.identify` pour chaque case occupée hors survol, et pour la pile portée | [screen_menus.py:582](../src/minecraftia/screen_menus.py), [screen_menus.py:669](../src/minecraftia/screen_menus.py) |
| Contrat | Protocole `IconReader.identify(frame, rect, captured_at) -> Field[str \| None]` | [screen_reading.py:23](../src/minecraftia/screen_reading.py) |
| Empreinte exacte | Hachage des pixels de l'icône à l'échelle connue, zones de quantité et de durabilité neutralisées ; case vide = fond uni | [screen_icons.py:69](../src/minecraftia/screen_icons.py) (`IconGeometry`), [:128](../src/minecraftia/screen_icons.py) (`fingerprint_icon`) |
| Calibration | `empreinte -> identifiant` par profil client, échelle et géométrie ; collision ⇒ inconnue ; lecture stricte | [screen_icons.py:178](../src/minecraftia/screen_icons.py), [runtime/icon_store.py:29-70](../runtime/icon_store.py) |
| Lecteur | `FingerprintIconReader` : correspondance exacte, sinon « icône jamais apprise » ; confiance 0,95 | [screen_icons.py:257-295](../src/minecraftia/screen_icons.py) |
| Apprentissage par survol | Fonctions **pures** : `plan_hovers` (quelles cases), `read_tooltip_name` (nom lu par gabarits de police), `item_names_from_lang` (nom → identifiants), `learn_from_hover` (refus si illisible, absent, ambigu, instable) | [screen_icons.py:319](../src/minecraftia/screen_icons.py), [:394](../src/minecraftia/screen_icons.py), [:415](../src/minecraftia/screen_icons.py), [:431](../src/minecraftia/screen_icons.py) |
| Ressources du client | `decode_png` (PNG 1, 2, 4 et 8 bits, palette, `tRNS`), `read_png(chemin, membre)` dans un jar ou un dossier, `read_lang`, `read_lang_from_assets` (index puis `objects/<2>/<sha1>` vérifié), `read_configured_lang` | [runtime/client_files.py:140](../runtime/client_files.py), [:249](../runtime/client_files.py), [:293](../runtime/client_files.py), [:310](../runtime/client_files.py), [:347](../runtime/client_files.py) |
| Configuration | Clé facultative `screen` : `instance_dir`, `font_path/member`, `lang_path/member` ou `assets_dir/index`, `version`, `loader`, `plugin_titles` ; **clés inconnues refusées** | [state.py:41-66](../src/minecraftia/state.py) |
| Chargement | `load_icon_reader(calibration_dir, profile)` charge `reports/screen/icons-<profil>-s<échelle>-<géométrie>.json` ; `scripts/mc.py` passe `reports/screen` | [runtime/screen_observer.py:77-87](../runtime/screen_observer.py), [scripts/mc.py:117](../scripts/mc.py), [:168](../scripts/mc.py) |
| Du lecteur au moteur | Une case occupée à l'objet inconnu rend **tout son groupe** inconnu (`None`), donc aucune pile source ne peut être choisie | [screen_observation.py:342-366](../src/minecraftia/screen_observation.py), [screen_actions.py:597-611](../src/minecraftia/screen_actions.py) |

Trois constats qui fondent la proposition.

- **Rien n'alimente la calibration.** `plan_hovers` et `learn_from_hover` ne sont appelés nulle part hors des tests ; `reports/screen/` ne contient que `aim.json` : aucun fichier de calibration d'icônes n'a jamais été produit. Le lecteur est donc « branché » mais vide, et toute icône est « jamais apprise ». L'apprentissage décrit en 1.16-1.18 d'observation-ecran.md a été fait hors jeu avec des empreintes étiquetées à la main.
- **Le seul savoir d'identité disponible est celui du survol** (nom d'infobulle → langue), jamais exploité sans l'opérateur, et il coûte une entrée de pointeur par case.
- **L'empreinte exacte est liée au profil complet** (`ClientProfile.fingerprint` inclut la résolution et la langue), alors que l'apparence d'une icône ne dépend que de la version, du chargeur, des packs et de l'échelle : une simple modification de la taille de la fenêtre invaliderait tout ce qui serait appris.

## 3. Ressources réellement disponibles (instance FTB vanilla 1.20.6) [mesuré hors jeu]

Lecture seule, sans copie dans le dépôt. Les chemins sont relatifs au dossier `%LOCALAPPDATA%\.ftba\` de l'application FTB ; la configuration de qualification (`captures/qualification-e6/config-qualification.json`, clé `screen`) désigne déjà le jar pour la police et la langue.

| Ressource | Chemin relatif | Format et contenu constaté |
| --- | --- | --- |
| Instance | `instances/minecraft 1206/` | `options.txt` (`resourcePacks:[]`, `lang:en_us`, `guiScale:0`), `resourcepacks/` **vide**, **aucun dossier `mods/`**, `instance.json` (`mcVersion` 1.20.6, `modLoader` « 1.20.6 », fenêtre 2752 × 1104) |
| Jar du client | `bin/versions/1.20.6/1.20.6.jar` | ZIP de 26 565 641 octets, 23 403 entrées, racine `assets/minecraft/` |
| Descripteur de version | `bin/versions/1.20.6/1.20.6.json` | `assetIndex.id = 16`, `mainClass net.minecraft.client.main.Main`, arguments `--gameDir`, `--assetsDir`, `--assetIndex` |
| Textures d'objets | jar : `assets/minecraft/textures/item/*.png` (602) et `textures/block/*.png` (1 061) | PNG 16 × 16 : `coal.png` en palette 4 bits avec transparence, `torch.png` en RGBA 8 bits ; 937 PNG de modèles plats décodés **sans erreur** par `decode_png`. Aucune animation `.mcmeta` sous `textures/item/` ; `clock_00..63` et `compass_00..31` sont des fichiers séparés |
| Modèles d'objets | jar : `assets/minecraft/models/item/*.json` (1 751) et `models/block/*.json` (2 137) | JSON ; chaîne `parent` jusqu'à `builtin/generated` (objet plat), `builtin/entity` (rendu spécial) ou un modèle de bloc. **Pas de dossier `assets/minecraft/items/`** : le format de définition d'objet des versions plus récentes est absent de 1.20.6 |
| Langue | jar : `assets/minecraft/lang/en_us.json` ; index : `bin/assets/indexes/16.json` | 6 770 clés dont 451 `item.minecraft.*` et 1 047 `block.minecraft.*`. L'index (3 887 objets : 3 701 sons, 144 langues, 12 icônes…) donne les autres langues dans `bin/assets/objects/<2>/<sha1>` ; **il ne contient aucune texture d'objet** |
| Autres versions du lanceur | `bin/versions/` : 1.20.1, 1.20.1-forge-47.4.x, 1.21.1, neoforge-21.1.x ; `instances/ftb presents direwolf20 120/` | Présentes sur la machine, **non inspectées** (hors périmètre) ; elles serviront de variantes moddées à qualifier |

Conséquences : (i) les textures et les modèles d'objets vivent **dans le jar**, pas dans l'index d'actifs : la clé `screen` n'a aujourd'hui aucun moyen de les désigner (il faut un chemin de jar, ou une liste de sources) ; (ii) le jar de 1.20.6 est exploitable par le décodeur et les lecteurs existants ; (iii) cette instance n'a ni pack ni mod : ces variantes ne sont pas encore qualifiables ici.

### 3.1 Ce que l'écran montre d'un objet plat [mesuré hors jeu]

Sur une capture existante d'un des essais de requalification (échelle 4, vanilla 1.20.6), j'ai superposé `textures/item/coal.png` agrandie par 4 (plus proche voisin) au fond de case `(139, 139, 139)`, puis cherché la meilleure position dans 60 trames. Résultat sur la case trouvée, **hors zone de quantité** :

- 1 632 pixels de fond : **tous exacts** (donc la silhouette alpha est exacte) ;
- 928 pixels opaques : **écart maximal de 1 niveau par canal**, 62 % exacts, 100 % à ± 1 (les écarts de 1 sont systématiques sur quelques teintes de gris, p. ex. 46 → 45, 54 → 53) ;
- la quantité (« 16 » en bas à droite) est la seule zone qui diffère, et elle est déjà neutralisée par `IconGeometry.count_zone`.

Un objet plat se prédit donc **à partir de ses fichiers**, à ± 1 près, sans avoir jamais été vu. La torche (texture de `block/torch`) n'a pas été retrouvée par cette recherche rapide dans les captures : à reprendre au lot ID1. La vérité terrain de la case n'est pas enregistrée dans la capture ; la concordance de 928 pixels est néanmoins sans équivoque pour du charbon.

## 4. Sources d'identité possibles

### 4.1 S1 — Gabarits calculés depuis les textures et modèles du client (objets plats)

Principe : pour chaque modèle `models/item/<id>.json` dont la chaîne de parents aboutit à `builtin/generated` avec **une seule couche** de texture 16 × 16, composer la texture (alpha) sur le fond de case à l'échelle effective `s`, puis comparer à la région 16 s × 16 s de la case. Le rendu étant un agrandissement au plus proche voisin, on échantillonne **un pixel par texel** (le centre de chaque bloc `s × s`) et on exige que le bloc soit uniforme : 16 × 16 × 3 octets par gabarit, comparaison vectorisée.

| Aspect | Constat |
| --- | --- |
| Couverture 1.20.6 [mesuré hors jeu] | 1 330 modèles d'objets ont un nom dans la langue. Plats à une couche 16 × 16 : **474 (35,6 %)**, dont le charbon, le lingot de fer, le fer brut, la torche, le seau, les seaux d'eau et de lave, la poudre de redstone, les rails, l'entonnoir, la porte de fer, le bâton, le pain |
| Non couverts par S1 | blocs 3D 665 (389 cubes pleins, 276 autres), œufs d'apparition 80 (teinte fixée dans le code, pas dans les fichiers), rendus spéciaux 62 (lits, bannières, boîtes de shulker, coffre, têtes, bouclier), objets dynamiques 36 (arc, arbalète, boussole, horloge, brosse, armures à surcharges), multicouches 7 (carte, potion, flèche à effet, étoile de feu d'artifice, armure de loup), animés 5 |
| Unicité [mesuré hors jeu] | Parmi les rendus de plats à une couche, deux rendus **distincts** diffèrent d'au moins 16 niveaux sur un pixel au moins ; mais **14 objets sont indiscernables ou presque** : motifs de bannière (8, même texture), `stick` / `debug_stick`, `golden_apple` / `enchanted_golden_apple`, `brown_mushroom` / `red_mushroom` (cases masquées par la quantité). Les disques de musique et la torche / levier ne diffèrent que de 3 à 10 pixels : **un score de proximité global est interdit**, il faut une borne sur *chaque* pixel |
| Coût [mesuré hors jeu] | Ouverture du jar 0,07 s, classement des 1 751 modèles 0,15 s, décodage de 937 PNG 0,29 s, soit **≈ 0,5 s une fois par profil** (puis cache). Appariement : ≈ 1 ms par case avec 474 gabarits (matrice 474 × 256 × 3) ; ≈ 65 ms pour 63 cases et la pile portée |
| Limites | Faits sur le moteur de rendu à qualifier : fond de survol et de sélection, pile portée sans fond (comparer seulement les texels opaques), texels semi-transparents (verre, bouteilles) à comparer sur fond connu seulement, **textures de packs non 16 × 16** (échantillonnage à définir : refus en première version), tout rendu teinté (cuir, potions, œufs) ou animé (reflet d'enchantement) laissé inconnu, chaîne de modèles d'une autre version (format `items/` ≥ 1.21.4) : S1 désactivée, échec fermé |
| Indépendance | Lit des fichiers déjà présents, lecture seule, sans mod ; s'adapte aux packs (sources lues dans l'ordre de `resourcePacks`) et aux mods (`assets/<espace>/…` de leurs jars) |

### 4.2 S2 — Blocs rendus en 3D dans l'inventaire

Les 665 modèles de blocs sont affichés par le client avec la transformation `gui` du modèle (`rotation [30, 225, 0]`, `scale 0.625` pour `block/block`) et un éclairage par face **qui n'est pas dans les fichiers**. On peut en approcher le rendu (389 cubes pleins : `cube_all`, `cube_column`, `cube_bottom_top`, `orientable`…) par un rastériseur de trois losanges, mais :

- le gain d'identité exige une mesure des facteurs d'ombrage par face sur le client réel (inconnus aujourd'hui) ;
- les 276 autres blocs (escaliers, dalles, clôtures, boutons, feuillages…) demandent un rastériseur de modèles à éléments multiples ;
- tout pack ou mod à rendu personnalisé casse l'hypothèse ; la tolérance ne pourrait plus être bornée par pixel.

Coût de développement élevé, risque de faux positifs plus grand que pour S1. **Reporté** tant que S3 + S4 couvrent les blocs au prix d'un survol chacun.

### 4.3 S3 — Infobulle au survol et fichier de langue

Principe existant : survoler la case (aucun clic), lire la première ligne de l'infobulle par les gabarits de police, retrouver l'identifiant par le fichier de langue (`item_names_from_lang`).

| Avantages | Limites |
| --- | --- |
| Générique : couvre blocs 3D, œufs, objets de mods, packs qui redessinent tout ; indépendant du rendu | Un nom n'est pas un identifiant : 12 noms partagés dans 1.20.6 (tessons, modèles de forgeage, `Brewing Stand`, `Cauldron`, `Flower Pot`…) → `NAME_AMBIGUOUS`, la pile reste anonyme |
| Fonctionne pour des objets que S1 ne sait pas prédire | Noms personnalisés (italique) et objets enchantés ou à effet (`Potion of Healing` absent des clés `item.*`) : illisibles ou inconnus, donc anonymes (sûr) |
| Se recoupe avec S1 : deux sources indépendantes qui concordent valent une preuve | Exige un mouvement de pointeur (entrée) et un curseur prouvé vide ; l'infobulle masque le titre et change la zone lue (dette connue) ; positionnement de l'infobulle mesuré à l'échelle 4 seulement |
| La langue du client est déjà lue (jar ou index d'actifs) | Les packs peuvent renommer (fichier de langue de pack) : lire les sources dans l'ordre des packs ; les mods fournissent leur propre langue |

Coût [estimé] : une lecture complète dure 0,5 à 1 s (mesuré, 1.20) et un survol avec stationnement 2,7 à 3 s (10.16), soit **≈ 3 à 4 s par objet distinct** la première fois. Pour une dizaine d'objets distincts **[estimé]**, une demi-minute à une minute au premier passage, puis plus rien grâce à S4.

### 4.4 S4 — Empreintes apprises lors de qualifications ou de survols

C'est la calibration existante : cache exact, strict, propre à un profil. Utile comme **mémoire de S3**, comme **référence de désaccord** (si S1 et S4 divergent, aucune n'est crue) et pour les objets que S1 ne couvre pas. Non transférable d'un client à l'autre, et elle ne remplace pas S1 : sans S1, chaque nouvel objet exige un survol.

### 4.5 Sources écartées

- **Modèle de vision local ou manageuse (B5, B6)** : écartés par Q1 ; hallucination possible, captures sensibles.
- **F3+H** : modifie un réglage du client (exclu depuis L5).
- **Commandes et mode créatif** (`/give`, `/data`, copie d'objet) : exigent des droits ou un mode de jeu que le chemin principal ne suppose pas.
- **OCR** : exclu par Q1.

## 5. Recommandation

### 5.1 Chaîne de décision (par case occupée, curseur garé)

1. **Case vide** (fond uni) : inchangé (`None`, confiance 0,9).
2. **S4** : empreinte exacte dans la calibration locale ⇒ identifiant (confiance 0,95).
3. **S1** : gabarits des ressources, tolérance du 5.3 ⇒ identifiant **seulement si un seul identifiant est candidat** (confiance 0,9, non recoupée).
4. **Désaccord S1 ≠ S4, ou plusieurs candidats ⇒ inconnu**, avec `Problem` `identity_conflict` ou `identity_ambiguous` nommant les candidats (sans coordonnées).
5. **Sinon : anonyme** (vignette + quantité), comme aujourd'hui.

À la demande d'une mission (jamais en boucle libre) : **survol** pour apprendre (S3 → S4) ou **confirmer** par l'infobulle ; deux sources concordantes donnent la confiance 1,0, réservée au recoupement dans `Field`.

### 5.2 Ordre de couverture et chiffres (1.20.6 vanilla, 1 330 objets nommés) [mesuré hors jeu]

| Étape | Objets couverts | Part | Coût d'exécution |
| --- | --- | --- | --- |
| 1. S1 plats à une couche | **460** (474 − 14 ambigus) | 34,6 % | ≈ 0,5 s à froid, ≈ 1 ms par case |
| 2. S3 + S4 : blocs 3D (665), œufs (80), rendus spéciaux (62) et tout ce que S1 laisse | les 870 restants, sauf les noms de langue partagés (12 noms en 1.20.6) et les cas ci-dessous | + ≈ 65 % au plus **[estimé]** | ≈ 3-4 s par objet distinct au premier passage |
| 3. S2 rendu des cubes pleins (optionnel) | + 389 sans survol | seulement si le coût de l'étape 2 est jugé trop lourd | élevé en développement |
| Restent anonymes | enchantés, potions, flèches à effet, cartes, bannières personnalisées, objets renommés, noms ambigus, objets teintés | part à mesurer en qualification | refus motivé |

Le périmètre de la mission du dépôt ([tasks/](../tasks/collect_iron_farm_materials.md) : « tout ce qui est disponible » dans les coffres) mêle plats (lingot de fer, seau, entonnoir, rail, redstone) et blocs (bloc de fer, minerai, planches, four, coffre) : **S1 seul ne suffit pas**, S1 + S3/S4 oui.

### 5.3 Tolérances et règles

- Tolérance par pixel **L∞ ≤ 3** par canal sur chaque pixel opaque visible (mesuré : 1 sur le charbon, marge × 3) et **silhouette exacte** : un texel transparent doit montrer exactement le fond. Pas de score global ni de moyenne : les disques de musique ne diffèrent que de 3 à 10 pixels.
- Zones de quantité et de durabilité d'`IconGeometry` : elles **n'excusent plus** un texel. Un texel qui s'écarte du gabarit n'y est admis que s'il a la couleur de ce que l'interface dessine par-dessus : chiffre blanc ou son ombre `(63, 63, 63)` dans la zone de quantité, fond noir ou remplissage de couleur pleine (bleu nul, rouge ou vert maximal) dans la zone de durabilité ; tout autre écart (liquide d'une potion, par exemple) écarte le gabarit. Règle générale : une case n'est identifiée à un gabarit que si **tous** ses texels sont expliqués par lui (aucun texel observé hors du gabarit, aucun texel du gabarit absent), seul un chiffre ou une barre pouvant les recouvrir. Conséquence : un objet à couche teintée (potion, flèche à pointe, cuir teint) n'est jamais identifié au gabarit d'une autre couche (la bouteille vide pour la potion) ; il reste inconnu tant que la teinte n'est pas connue. Un objet qui ne se distingue de son concurrent que par un texel de la zone dont la couleur pourrait être celle d'un chiffre reste ambigu ; ce n'est plus le cas dès que la couleur ne peut pas être celle d'un chiffre ou d'une barre (brown/red_mushroom en 1.20.6 : distingués). **Pile portée (fond inconnu).** Seuls les texels opaques du gabarit sont comparés : le lecteur ne peut pas voir une couche ajoutée qui ne recouvre que des texels non opaques du gabarit (liquide d'une potion dans la panse d'une bouteille : la bouteille vide et la potion ont les mêmes texels opaques). Règle : un gabarit qui **enclôt** des texels non opaques (transparents ou semi-transparents sans chemin, par les côtés, jusqu'au bord de l'icône ; `TemplateSet.hollow`) n'est jamais rendu pour une pile portée, même candidat unique : état `insufficient`, sans identité (« contour fermé »). Une bouteille portée vide n'est donc plus identifiée, car rien ne la distingue d'une potion dont le liquide se confond avec le monde ; la case d'inventaire (fond connu) reste inchangée. Mesure sur le jar 1.20.6 : sur 606 gabarits identifiables en pile portée, 103 ont un contour fermé (bouteille de verre, portes, rails, échelles, toiles d'araignée, vitres…) et ne le sont plus ; 503 le restent (charbon, lingots, pomme dorée, flèche, torche…). Le seul objet à couche ajoutée dont la couche de base égale un gabarit sur ses texels opaques est la potion (32 texels de liquide, tous dans l'intérieur enclos de `glass_bottle`) ; la flèche à pointe (`tipped_arrow`) a une base différente de `arrow`, et `honey_bottle` est un sur-ensemble de `glass_bottle` (déjà ambigu). Limite restante : une couche ajoutée **hors** de tout contour fermé (silhouette ouverte) resterait invisible ; elle n'existe pas sur 1.20.6 (aucune paire mesurée), mais reste à qualifier pour un pack ou un mod.
- **Unicité** : le meilleur candidat est accepté seulement s'il est le **seul identifiant** sous la tolérance. Deux candidats ⇒ ambigu, on n'en prend pas un « le plus proche ».
- Un texel de gabarit non uniforme dans la case (bloc `s × s` non constant), une échelle non entière ou un pack aux textures non 16 × 16 ⇒ S1 désactivée pour ce profil, `Problem` explicite.
- Pile portée : comparer les seuls texels opaques (fond inconnu) ; texels semi-transparents ignorés **et comptés** : trop d'ignorés ⇒ inconnu.
- Reflet d'enchantement, durabilité, teinte : inchangé, inconnu (jamais « presque »). Seule exception de portée : une pile à reflet animé reste inconnue, mais ses **candidats** excluent les gabarits de silhouette incompatible (le reflet est additif et limité aux texels opaques) ; voir ID3 et la section 10.40 de [execution-ecran.md](execution-ecran.md).

### 5.4 Confirmation par l'infobulle

Tant qu'une variante n'est pas qualifiée (profil, échelle, packs), l'identification S1 d'une pile **source d'une action qui déplace** est confirmée par un survol (nom d'infobulle = nom de langue de l'identifiant). Désaccord ⇒ la pile est inconnue et l'action refusée. La confirmation devient facultative (`ambiguous` ou `never`) une fois la variante qualifiée en jeu.

### 5.5 Comportement en cas de doute

Une pile douteuse reste **anonyme** et ne bloque que ce qui en dépend :
- aujourd'hui, une seule pile inconnue rend le groupe entier inconnu et supprime `transfer_exact` ; je propose que le moteur distingue « pile non identifiée » de « case non lue » (question I6), pour qu'un inventaire contenant un bloc non appris ne masque pas le charbon identifié à côté ;
- la manageuse reçoit le motif (`item_unidentified` avec le nombre de piles et la raison : jamais apprise, ambiguë, enchantée, pack inconnu), pas seulement « capacité indisponible ».

## 6. Impacts

### 6.1 Protocole JSON/MCP v1

Inchangé. Ajouts **additifs** seulement : `context.observation.identity` (mode, sources actives, nombre de piles identifiées par source, piles non identifiées avec motif, sans coordonnées ni chemins) et un `detail` plus précis de `context.observation.execution.transfer_exact`. Les anciens clients ignorent ces clés. Test de compatibilité dans le lot qui les introduit.

### 6.2 Configuration (clés additives, jamais obligatoires)

Clés **additives** de `screen` (à ajouter à `SCREEN_KEYS`, qui refuse aujourd'hui toute clé inconnue) :

```json
"screen": {
  "client_jar": "<chemin du jar du client>",
  "resource_sources": ["<jar, zip ou dossier de pack ou de mod>", "…"],
  "identity": {"mode": "auto", "tolerance": 3, "confirm_by_tooltip": "mutating", "max_hover_per_read": 4}
}
```

Valeurs par défaut sûres : sans `client_jar`, S1 est désactivée (inconnu, motif `identity_sources_missing`) ; `mode` ∈ `auto`, `templates`, `hover`, `off` ; ordre de `resource_sources` = priorité décroissante (le premier pack qui fournit un chemin l’emporte, `client_jar` en dernier, choix retenu en ID2), à qualifier avec `resourcePacks` d'options.txt. Un fichier de configuration actuel reste valide tel quel.

### 6.3 Mémoire et fichiers locaux

La mémoire du monde ne change pas de schéma : seules les piles identifiées y entrent, avec `metadata.provenance.identity` (valeurs `template`, `tooltip`, `learned`, `cross_checked`), additif comme en Q9 ; les piles anonymes y sont comptées, jamais nommées. Cache des gabarits : `reports/screen/identity-<clé>.json` (ou `.npz`) hors Git, clé = sha256 des sources (taille, date et empreinte du jar et des packs) + échelle + version de l'algorithme. Calibration `icons-*.json` : format 1 lu comme avant ; une clé d'identité propre (version, chargeur, packs, échelle, **sans résolution ni langue**) évite de tout réapprendre quand la fenêtre change de taille (question I7).

### 6.4 Performances

[mesuré hors jeu] 0,5 s à froid par profil ; 1 ms par case. [estimé] 3 à 4 s par objet distinct pour S3. Un budget d'âge de lecture ≤ 1,5 s reste respecté car S1 ajoute < 0,1 s à une lecture de 0,5 à 1 s ; le survol n'intervient qu'entre deux lectures, jamais dans une lecture.

### 6.5 Sécurité et confidentialité

- Lecture seule des ressources (déjà acquise par Q2) ; aucun fichier écrit dans l'instance, aucune extraction hors `reports/`.
- Les chemins de jar et d'index ne figurent ni dans les journaux partagés ni dans `context` (les chemins réels restent dans `config.local.json`).
- **La ligne de commande d'un processus Java Minecraft contient `--accessToken`** : toute détection automatique (I8) ne doit lire que les arguments d'une liste blanche (`--gameDir`, `--assetsDir`, `--assetIndex`, `--version`, classpath), ne jamais journaliser ni stocker la ligne.
- Aucun asset de Mojang ou de pack dans le dépôt ni dans les tests : les tests fabriquent de petits jars synthétiques.

## 7. Questions pour le joueur

Numérotées I1 à I10 (pour ne pas les confondre avec Q1–Q10 d'observation-ecran.md ni N1–N12 d'execution-ecran.md). Les décisions de produit et d'architecture se valident avant tout code.

I1. **Source principale d'identité : gabarits calculés depuis les textures du client (S1), complétés par l'infobulle et l'empreinte apprise (S3 + S4), le rendu 3D des blocs (S2) reporté ?** Alternative : S3 + S4 seuls (plus simple, mais 3 à 4 s par objet distinct et une entrée de pointeur pour tout, charbon compris). *Recommandation* : **S1 + S3/S4**, S2 seulement si l'étape 2 s'avère trop lente en qualification.

I2. **Étendre Q2 aux textures et modèles d'objets ?** Q2 couvre la police, la langue et les packs actifs ; S1 lit aussi `textures/item`, `textures/block` et `models/` du jar du client, des packs actifs et des mods, toujours en lecture seule, jamais copiés. Nouvelle clé `screen.client_jar` et liste `screen.resource_sources`. *Recommandation* : **oui**, caches sous `reports/` uniquement.

I3. **Tolérance et règles anti-devinette (5.3) : L∞ ≤ 3 par pixel, silhouette exacte, un seul candidat, désaccord = inconnu, packs non 16 × 16 non pris en charge ?** *Recommandation* : **oui**, valeurs de départ à qualifier, tolérance réglable dans `identity.tolerance`.

I4. **Confirmer par l'infobulle la pile source d'une action qui déplace, tant que la variante n'est pas qualifiée ?** Coût : un survol (≈ 3 s) par transfert. *Recommandation* : **oui** (`confirm_by_tooltip: "mutating"` par défaut) ; passage à `ambiguous` après qualification de la variante (vanilla 1.20.6 solo d'abord).

I5. **Autoriser l'apprentissage par survol pendant une mission ?** Mouvements de pointeur sans clic, curseur vide prouvé, circuit de validation habituel, journalisés ; paresseux (seulement les piles dont la quantité correspond à la sous-mission), au plus 4 survols par lecture et un budget par mission. *Recommandation* : **oui, automatique et borné** ; sans cette autorisation, l'apprentissage reste réservé à une commande d'opérateur (`screen-session`).

I6. **Représentation d'une pile non identifiée dans l'observation du moteur.** Aujourd'hui une seule pile inconnue masque tout son inventaire (`screen_observation.py:365`). Option A : statu quo. Option B : marqueur interne additif de pile **non identifiée** (jamais exposé comme objet), qui ne bloque que les actions dépendantes, avec comparaison avant/après par vignette et quantité comme en E6.5. Option C : identifiant provisoire local (`unknown:<empreinte>`), plus simple mais il traverse les formats et pourrait entrer en collision avec un espace de noms de mod. *Recommandation* : **B**, avec tests de non-régression du moteur et du protocole (changement d'interface entre composants : à discuter avant code).

I7. **Clé de calibration et de cache.** Séparer la clé d'identité (version, chargeur, packs, échelle) de l'empreinte du profil client, sans modifier le format 1 des fichiers existants (nouvelle famille de fichiers) ? Aucun fichier de calibration n'existe sur la machine de qualification. *Recommandation* : **oui**.

I8. **Détection automatique des chemins (jar, index d'actifs, packs).** Configuration explicite d'abord ; ensuite détection indépendante du lanceur depuis la ligne de commande du processus de jeu déjà identifié (`--gameDir`, `--assetsDir`, `--assetIndex`, classpath), en lecture seule, liste blanche d'arguments, jamais journalisée à cause du jeton d'accès. *Recommandation* : **configuration explicite au lot ID2, détection au lot ID5 après votre accord** (c'est la dette « chemins de police et de langue » d'etat.md).

I9. **Objets non identifiables (enchantés, potions, œufs, bannières personnalisées, objets renommés).** Rester anonymes et refuser les missions qui les désignent, ou accepter une désignation par case confirmée par l'opérateur ? *Recommandation* : **rester anonymes et refuser avec motif** ; la manageuse reformule la mission avec des objets identifiables. Aucune saisie d'opérateur dans le chemin principal.

I10. **Qualification en jeu : objets, variantes, autorisation.** Série 1 sur `MinecraftIA-Qualification` restauré (vanilla 1.20.6 solo, échelles 2, 3 et 4) avec des `/give` d'opérateur : charbon, lingot de fer, fer brut, torche, seau, entonnoir, bloc de fer, planches de chêne, minerai de fer, four, coffre, lit blanc, pomme dorée enchantée. Série 2 : un pack de ressources 16 ×, puis une instance moddée (l'instance de modpack présente sur la machine), puis un serveur. *Recommandation* : **accord par série d'essais** (N12), chef de projet en opérateur, joueur disponible pour F8 ; aucune série moddée ou serveur avant la fin de la série 1.

## 8. Découpage en lots testables

Les lots respectent la répartition des écritures de [delegation.md](pilotage/delegation.md) : chacun a sa liste de fichiers. Niveau de preuve initial : simulation, avec des jars synthétiques.

| Lot | Contenu | Fichiers (nouveaux ou modifiés) | Tests |
| --- | --- | --- | --- |
| **ID1** (pur) | Résolveur de modèles (`parent`, `textures`, `builtin/generated`, couches), rendu de gabarit à l'échelle `s` sur fond connu, appariement avec tolérance, unicité et ambiguïté, `TemplateIconReader` (`IconReader`) | `src/minecraftia/screen_templates.py` (nouveau) | Jar synthétique : charbon palette 4 bits, torche RGBA, paire ambiguë, paire proche à 3 pixels, tolérance 3 acceptée et 4 refusée, texel non uniforme, échelle non entière, texture 32 ×, modèle inconnu, pile portée sur fond inconnu, désaccord S1/S4 |
| **ID2** | Lecture des sources (jar, zip, dossier ; ordre de priorité), clés `screen.client_jar`, `resource_sources`, `identity`, cache sous `reports/`, `CompositeIconReader` (S4 → S1 → inconnu), `Problem` explicites | `runtime/client_files.py`, `runtime/screen_observer.py`, `src/minecraftia/state.py`, tests associés | Configuration actuelle inchangée, clés inconnues refusées, jar illisible ou tronqué, cache périmé, chemin hors dossier, aucune écriture dans l'instance |
| **ID3** | Pile non identifiée vs case non lue dans l'observation moteur (I6), `context.observation.identity`, motif `item_unidentified` | `src/minecraftia/screen_observation.py`, `screen_actions.py`, `engine.py`, `screen_adapter.py` | Non-régression du moteur et du protocole v1, anciens clients, `transfer_exact` avec une pile anonyme voisine inchangée, refus motivé |
| **ID4** | Câblage du survol : `hover_slot` de `ScreenControl`, repérage automatique de la zone d'infobulle, `learn_from_hover`, confirmation (I4), persistance `icon_store`, budgets | `runtime/screen_control.py`, `src/minecraftia/screen_icons.py`, `screen_click.py` | Entrées simulées : curseur non vide, infobulle masquée, arrêt, perte de focus, relâchement après échec, budget épuisé |
| **ID5** | Détection automatique des chemins depuis les dossiers de l’instance et du lanceur (I8, décision du 2026-12-14 : jamais la ligne de commande) | `runtime/client_files.py`, `runtime/screen_observer.py` | Aucune ligne de commande ni fichier de compte lus, version exacte du jar, ambiguïté = échec |
| **ID6** (optionnel) | Rendu des cubes pleins (S2) | nouveau module | Seulement si les mesures de qualification le justifient |

**ID5 (réalisé, simulation et lecture seule sur l’instance FTB 1.20.6 vanilla).** Décision du joueur du 2026-12-14 : la détection ne lit jamais la ligne de commande du processus de jeu (elle contient le jeton d’accès) ni aucun fichier de compte. Pour les clés `screen` absentes (`font_path`, `client_jar`, source de langue), `runtime/client_files.py` cherche en lecture seule depuis `instance_dir`, ses quatre parents et leurs sous-dossiers `bin`, `.minecraft` et `minecraft` : `versions/<v>/<v>.jar`, `libraries/com/mojang/minecraft/<v>/minecraft-<v>-client.jar`, `versions/<v>/<v>.json` (clés `id`, `assetIndex.id`, `assets`) et `assets/indexes/<id>.json`. La version est `screen.version` ou, à défaut, celle de métadonnées d’instance à clés en liste blanche (`mcVersion` de `instance.json`, composant `net.minecraft` de `mmc-pack.json`, `gameVersion` de `minecraftinstance.json`) lorsqu’elles s’accordent. Un jar n’est retenu que si son `version.json` interne donne exactement cette version. Aucun candidat, ou plusieurs candidats de contenu différent, est un échec explicite (`context.client_paths`, emplacements relatifs à l’instance) ; une clé configurée l’emporte toujours ; `build_screen_observer(detect_paths=False)` coupe la détection. Changement de comportement : sans `client_jar` mais avec un jar détecté, l’identification par gabarits s’active (`identity.mode: "off"` la coupe). Non couvert : jars d’avant 1.14, disposition de lanceur absente de la liste (configuration explicite), instance moddée ou serveur.

**Noms d’objets des mods (identification par infobulle, 2026-12-14).** La table nom → identifiants lit aussi, en lecture seule, les jars du dossier `mods/` du jeu (celui de `options.txt`, ou `.minecraft`/`minecraft` de l’instance) : pour la langue active du client, les fichiers `assets/<espace>/lang/<langue>.json` fournissent les clés `item.<espace>.<nom>` et `block.<espace>.<nom>` → `<espace>:<nom>`. Seules les clés de l’espace qui porte le fichier sont retenues (jamais `minecraft`), aucun code de mod n’est chargé, rien n’est écrit. Un nom porté par plusieurs identifiants (vanilla et mod, ou deux mods) reste ambigu. Bornes : 4 096 jars, 128 Mio de langue, 200 000 noms ; un jar illisible est ignoré et signalé dans `context.mod_names.problems`. Limites : formats `.lang` anciens, jars imbriqués, sous-dossiers de `mods/`, repli sur `en_us` et noms redéfinis par un pack de ressources non couverts ; testé avec des jars factices seulement. Sans dossier `mods/`, comportement inchangé.

Ordre : ID1 → ID2 → (ID3 ‖ ID4, fichiers disjoints) → qualification → ID5. Vérifications de chaque lot : `ruff check`, `unittest`, `compileall`, `pip check` ([AGENTS.md](../AGENTS.md#tests-mondes-et-données-de-travail)) ; README mis à jour avec les clés de configuration et la procédure.

## 9. À qualifier en jeu

Vanilla 1.20.6, solo, monde `MinecraftIA-Qualification` restauré, aucun autre monde :

1. Rendu réel des objets plats : écart par pixel sur les 12 objets de la série 1, aux échelles 2, 3 et 4 ; fond au survol, case sélectionnée, case du bas de la barre ; pile portée au point de stationnement ; texels semi-transparents.
2. Torche et autres textures de `block/` (la recherche hors jeu du 3.1 ne l'a pas retrouvée).
3. Zones neutralisées : quantité à 2 et 3 chiffres, barre de durabilité, objets enchantés (doivent rester inconnus).
4. Infobulle : repérage automatique de la zone aux échelles 2, 3 et 4 ; noms ambigus (doublons) et objets renommés refusés ; temps réel d'un survol avec stationnement.
5. Confirmation S1 + S3 sur la pile source d'un `transfer_exact` : parcours complet `json --screen` du 10.18 (ouverture, transfert de 16 charbons, fermeture, vérification).
6. Variantes, plus tard et séparément : pack de ressources, ordre des packs, pack serveur non listé dans `options.txt` (S1 doit se désactiver ou ne rien identifier à tort), modpack Forge, serveur.

Résultats à consigner par version, chargeur et mode (solo ou serveur), en distinguant simulation, rejeu de captures et direct, comme dans les sections 10.x d'execution-ecran.md.

## 10. Vérification contre AGENTS.md

- **Sans mod, tout client** : S1, S3 et S4 reposent sur les pixels et les fichiers du client ; aucune capacité n'exige un backend instrumenté.
- **Rien de codé en dur** : sources, ordre des packs, tolérance, mode et confirmation sont configurables ; le fond de case, l'échelle et la géométrie viennent du profil mesuré.
- **S'adapter sans modifier le client** : lecture seule ; aucune modification d'`options.txt`, aucune option F3+H.
- **Mêmes invariants d'action** : le survol d'apprentissage et de confirmation passe par la validation habituelle, avec observation distincte et relâchement garanti ; une identification ne remplace jamais l'observation exigée par le moteur.
- **Protocole, formats, mémoire** : v1 inchangé, ajouts additifs, calibration format 1 lisible ; les changements d'interface (I6, I7) sont soumis au joueur.
- **Dépendances** : aucune nouvelle (numpy déjà retenu, Q1) ; aucune installation requise.
- **Données de travail** : gabarits et caches sous `reports/` (ignoré) ; aucun asset ni chemin réel dans les fichiers partagés.
- **Niveau de preuve** : les chiffres de la section 3 et du 5.2 sont des mesures hors jeu sur les fichiers de l'instance et sur une capture existante ; **aucune identification n'est qualifiée en direct** à ce stade.

## Décision du joueur (2026-12-13)

Les dix recommandations I1 à I10 sont validées telles quelles, dont I6 (option B : marqueur interne additif des piles non identifiées dans le moteur, protocole inchangé). Point à régler avant la série 1 de I10 : qualifier les échelles GUI 2 et 3 suppose un réglage du client différent de celui de l’instance ; l’outil ne modifie pas les réglages du client, il faut donc convenir avec le joueur de la manière de les obtenir.

## Avancement

- **ID1 (2026-12-13, simulation)** — `src/minecraftia/screen_templates.py` et `tests/test_screen_templates.py` (39 tests, données synthétiques). Mesuré sur le jar 1.20.6 en lecture seule : 477 objets plats nommés couverts, 22 ambigus (les 14 prévus plus les 8 portes en cuivre, de même texture), 455 identifiables ; construction 0,28 s, table des indiscernables ≈ 3 s à froid, appariement ≈ 5 ms par case (au lieu de 1 ms estimé), à surveiller face au délai de 1,5 s. Limites connues : seule la zone de quantité d’`IconGeometry` est neutralisée (une quantité à trois chiffres, possible sur un client moddé, déborde de cette zone : la case reste alors non appariée, jamais mal identifiée) ; textures non 16 × 16 et format `items/` de 1.21.4+ non couverts (`TEXTURE_SIZE`, `MODEL_MISSING`). Le conflit S1/S4 rend la case illisible avec `identity_conflict` ; le `Problem` explicite relève d’ID3. Aucun câblage : rien ne change en jeu avant ID2.
- **ID2 (2026-12-13, simulation)** — Sources en lecture seule (`runtime/client_files.py` : jar, zip ou dossier de pack, priorité décroissante, chemins sûrs, taille bornée, source défaillante → `Problem` sans chemin et pile refusée), clés facultatives `screen.client_jar`, `resource_sources` (16 au plus) et `identity` (`mode`, `tolerance`, `confirm_by_tooltip`, `max_hover_per_read` ; les deux dernières sans effet avant ID4), cache `identity-<clé>.json` sous le dossier de calibration (`runtime/identity_store.py`, refusé dans l’instance ou un pack), lecteur composite pur S4 → S1 → inconnu (`src/minecraftia/screen_identity.py`), câblage dans `runtime/screen_observer.py` seulement si une source est configurée. Ajout additif `identity_sources` (mode, gabarits, cache) au contexte des ressources, présent seulement si l’identification est configurée ; `context.observation.identity` reste à ID3. Hors jeu sur le jar 1.20.6 : 623 gabarits, 0,41 s à froid, 0,03 s depuis le cache, jar inchangé ; **aucune identification réussie sur capture réelle** : le seul charbon trouvé est en barre rapide (fond translucide → texel non uniforme) et le lecteur de pile portée rend 19 candidats (vitres teintées peu opaques) ; une case de coffre reste à mesurer en jeu. Limite : sans `instance_dir`, la protection du cache contre l’instance n’est pas vérifiable.
- **Premier essai en jeu (2026-12-13, sur `1507396`)** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde de qualification restauré, échelle 4, configuration de qualification augmentée de `client_jar` (copie locale ignorée). Préparation par l’opérateur (16 charbons par `/give`), `open` par `screen-session`, puis `mc.py observe` (lecture seule, aucune entrée) : la case 54 (barre de l’inventaire dans le menu du coffre) est lue `minecraft:coal`, « gabarit unique (case) », quantité 16 ; gabarits depuis le cache (623). Après `transfer 54` par `screen-session` (effet prouvé), nouvelle lecture seule : la case 0 du coffre est lue `minecraft:coal` ×16 de la même façon. Aucune autre case n’a reçu d’identité. Reste : échelles 2 et 3, autres objets de la série 1 (I10), pile portée, barre rapide hors menu, et le transfert par le catalogue (`json --screen`).
- **ID3 (2026-12-13, simulation)** — Pile non identifiée distinguée d'une case non lue dans l'observation du moteur (I6, option B), protocole v1 inchangé. `Observation.unidentified` (marqueur interne, jamais sérialisé : `public()` ne change pas, `chest_slots` / `player_slots` restent `None` quand un groupe contient une pile non identifiée) porte une vue complète des inventaires (`UnidentifiedStack` : quantité, motif, candidats). Sont « non identifiées » les cases occupées dont la quantité et la vignette sont lues et l'objet inconnu ; une case non lue (curseur, infobulle, quantité illisible) rend toujours le groupe inconnu, et `to_engine` sans `thumbnails` garde le comportement antérieur. Motifs : `ambiguous`, `conflict`, `insufficient`, `unmatched` (gabarits lus, aucun ne correspond : enchanté, teinté, hors gabarits), `unknown` (jamais apprise, aucun lecteur, illisible).
  - **Règle retenue (rend `item_unidentified`).** Une pile non identifiée, dans l'un ou l'autre inventaire, peut être l'objet demandé : le stock n'est pas établi et la pile déplacée pourrait fusionner avec elle. Elle n'est écartée que si l'on **prouve** qu'elle n'est pas cet objet : (1) le lecteur par gabarits l'a lue et l'ensemble complet de ses candidats (`Field.candidates`, additif, hors égalité ; omis de la sérialisation lorsqu'il est absent, publié — éventuellement vide — pour une pile lue par gabarits, animée comprise) exclut l'objet, (2) le gabarit de l'objet est confirmé par une pile identifiée du même objet dont un gabarit concorde (la pile source elle-même pour `resolve_transfer_source`). Une pile qui rendrait comme l'objet serait alors reconnue comme lui ; ne pas l'être prouve un rendu différent, donc une pile non fusionnable avec la source. Sans confirmation, ou avec des candidats inconnus (`None`) ou incluant l'objet, refus avant toute entrée. **Pile à reflet d'enchantement animé (2026-12-14, simulation et rejeu local)** : l'icône n'est pas uniforme mais garde sa silhouette ; le lecteur la déclare `animated`, jamais identifiée, avec pour candidats les gabarits dont la silhouette est compatible (texel observé hors du gabarit, ou texel opaque du gabarit nettement plus sombre que l'observation : écarté dès 4 texels, marge de 12 niveaux) et exige un gabarit témoin de même silhouette et un fond net ; sinon aucun candidat, donc refus conservé. La preuve de l'effet (`verify_transfer`, prise et pose) compare cette pile par quantité, silhouette (`animated:<signature>` dans la preuve du champ) et état animé au lieu de sa vignette, qui change à chaque lecture ; toute autre différence est une contradiction (`other_state`), et une pile animée n'est jamais source (`stack_precondition`). La reprise après redémarrage reste fermée (observation stockée publique, groupe inconnu). Voir 10.40. Les piles non identifiées ne sont jamais source (la source se désigne par objet et quantité) ni comptées dans le stock.
  - **Preuve du résultat.** `verify_observed` exige les variations exactes des seules piles identifiées et que chaque pile non identifiée reste à la même position avec la même quantité ; toute fusion, disparition ou apparition la fait refuser. Le moteur ne compare pas la vignette (un reflet d'enchantement l'anime) ; la preuve visuelle de l'effet (vignettes des autres cases) reste celle du clic de case, `verify_transfer`. `same_evidence` compare les piles non identifiées par position et quantité seulement (motif et candidats peuvent varier d'une lecture à l'autre) et retient désormais aussi le contenu identifié d'un groupe dont le champ public est `None`.
  - **Contexte.** `context.observation.identity` (additif, présent avec un lecteur composite actif, c'est-à-dire quand l'identification est configurée et ses sources chargées) : `sources`, `menu`, puis `identified`, `unidentified`, `unidentified_by_reason`, `unread` pour les cases occupées du dernier menu lu ; aucune coordonnée, aucun chemin, aucun objet. `transfer_exact` reste offert avec une pile non identifiée (`screen_policy._quality` : case occupée, quantité et vignette lues, objet seul inconnu = case lue ; une case non lue retire toujours la capacité), **seulement quand l'identification par gabarits est active** (`ScreenAdapter.identification_active`, source `templates`). Sans elle (lecteur nul ou d'empreintes seul), comportement antérieur : groupe inconnu pour le moteur, `transfer_exact` retiré du masque avec le motif `unreadable` ; `limits.unidentified` de la capacité énonce la règle ; le détail d'`execution.capabilities.transfer_exact` signale que ce cas est qualifié en simulation seulement. Le refus apparaît dans la réponse de `propose` (`status: refused`, `code: precondition`, `reason` commençant par `item_unidentified`) ; le jeu de codes du protocole v1 n'est pas étendu.
  - **Limites.** Reprise après redémarrage du processus (`verify_persisted_effect`) : l'observation stockée est publique, donc sans le marqueur ; avec une pile non identifiée le groupe est inconnu et l'effet reste non prouvé (échec fermé). La preuve de l'effet au niveau du clic (`verify_transfer`) compare encore les vignettes des autres cases : une pile à reflet d'enchantement animé est comparée par sa silhouette (voir ci-dessus). Candidats et vignettes sont à mesurer en jeu avec de vrais objets enchantés ou teintés.
- **ID4 (2026-12-13, simulation)** — Survol câblé dans le backend écran : `ScreenControl.hover_slot` (un déplacement gardé du pointeur, curseur vide prouvé, trame distincte, regarage, lecture garée neuve), `locate_tooltip` / `read_hover_tooltip` / `confirm_item_name` (`screen_icons.py`), `ClickSequencer.hover` et `leave` (`screen_click.py`), `needs_tooltip_confirmation` (`screen_identity.py`), `ScreenObserver.item_names` et `adopt_calibration` (`runtime/screen_observer.py`). Détail et motifs de refus : [execution-ecran.md 10.24](execution-ecran.md).
  - **Confirmation (I4), active.** `confirm_by_tooltip` : `mutating` (défaut) confirme avant le clic toute pile source identifiée par gabarits seuls (confiance 0,9) ; `ambiguous` seulement si plusieurs gabarits correspondaient ; `never` désactive. Accord = le nom d'infobulle désigne exactement l'identifiant dans la langue du client ; tout le reste (désaccord, illisible, ambigu, absent de la langue, aucune langue configurée) refuse **avant tout clic**. Une empreinte apprise (S4, déjà issue d'un survol) ou un recoupement S1 + S4 ne demande pas de survol. **Changement de comportement** : un `transfer_exact` qualifié en direct (10.19, 10.20) exige désormais un fichier de langue lisible et une infobulle lisible ; sans cela il est refusé (`tooltip_*`, `confirmation_unavailable`) ; `confirm_by_tooltip: "never"` rend l'ancien comportement. À requalifier en jeu.
  - **Apprentissage (I5).** Le joueur réserve le déclenchement à la commande d'opérateur `learn` de `screen-session`. `learn_by_hover` applique `max_hover_per_read` à chaque appel et un budget de 12 survols (`MISSION_HOVER_BUDGET`) pour la session opérateur. Les empreintes apprises sont persistées avant adoption. Un nom illisible, absent ou ambigu, une empreinte instable ou une collision empêchent l'apprentissage. Le code interne `want_identification` est sans appelant dans les parcours publics.
  - **Limites.** Infobulle mesurée seulement à l'échelle 4 en vanilla 1.20.6 (texte commun, une ligne) ; raretés colorées, noms personnalisés, plusieurs lignes : illisibles donc refusés. La table des noms vient de la langue du client seule (pas des packs ni des mods). Après correction du repérage du cadre, les trois survols de qualification à l’échelle 4 ont lu `Coal` et prouvé le retour du pointeur. Le résultat porte sur une infobulle ordinaire en anglais, sur une pile de charbon en solo vanilla. La confirmation et l’apprentissage par infobulle restent à qualifier. [Bilan 10.26](execution-ecran.md#1026-lecture-de-linfobulle-après-correction)
