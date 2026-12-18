# Backend d'observation par écran — proposition d'interface

**Statut : Validée par le joueur le 2026-12-11** (décisions Q1–Q10 en section 8.1). **Lot 0 livré (simulation)** : les contrats sont figés dans `src/minecraftia/` (modules en 8.3) ; les blocs Python ci-dessous les décrivent, le code fait foi en cas d'écart. Les lots L1–L9 ne sont pas commencés. Ce document prépare l'exigence E5 (observation sans mod) et sert ensuite à E6 (exécution) et E7 (catalogue). Date : 2026-12-11.

Principe directeur : l'écran du client est la seule source du chemin principal ([AGENTS.md](../AGENTS.md#indépendance-vis-à-vis-du-client-et-du-serveur)). Chaque valeur transmise au moteur porte sa source et son niveau de confiance. **Une valeur non validée n'est jamais devinée** : elle devient inconnue, et le moteur refuse l'action qui en dépend.

Faits sur Minecraft cités ci-dessous (contenu de F3, formats, comportement du curseur) : issus des connaissances générales sur la version 1.20.x, **non vérifiés dans ce dépôt**. Chacun est marqué « à qualifier » et doit l'être sur l'instance vanilla 1.20.6 avant d'être codé.

## 1. Contrat d'observation

### 1.1 Valeurs, source, qualité

```python
class Source(Enum):
    SCREEN = "screen"        # lu directement à l'écran
    DERIVED = "derived"      # calculé : écart entre deux lectures, recoupement, continuité d'interface
    CONFIG = "config"        # options.txt (lecture seule) ou configuration de session
    OPERATOR = "operator"    # saisi par le joueur (mode assisté)
    UNKNOWN = "unknown"

class Quality(Enum):
    OK = "ok"
    UNREADABLE = "unreadable"      # pixels présents, lecture non validée (glyphe ambigu, zone recouverte)
    MASKED = "masked"              # information absente de l'écran (F3 fermé, reducedDebugInfo, interface qui la cache)
    STALE = "stale"                # trop ancienne, ou trame antérieure à la barrière demandée
    INCONSISTENT = "inconsistent"  # recoupement ou continuité en échec

@dataclass(frozen=True)
class Field[T]:
    value: T | None            # None dès que quality != OK
    quality: Quality
    source: Source
    confidence: float          # 0..1 ; 1.0 réservé à une correspondance exacte validée par recoupement
    captured_at: float | None  # time.monotonic() de la trame d'origine (None pour CONFIG)
    evidence: str = ""         # règle et région utilisées, pour le journal (jamais de coordonnées réelles dans les docs)
```

La confiance **ne décide jamais seule** : le moteur applique des seuils par capacité, et une lecture de position près d'une limite exige un recoupement ([control-windows.md](control-windows.md#capture-coordonnées-et-heure) l'établit déjà).

### 1.2 Entrées de plateforme

```python
class FrameLike(Protocol):               # satisfait par runtime.win_capture.Frame (width, height, rgb, patch)
    width: int; height: int; rgb: bytes

@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int; pid: int; title: str
    client_box: tuple[int, int, int, int]
    dpi: int | None; foreground: bool; minimized: bool

@dataclass(frozen=True)
class CursorState:                       # GetCursorInfo, indépendant de l'image
    showing: bool                        # False quand GLFW capture la souris en jeu (à qualifier)
    client_xy: tuple[int, int] | None

@dataclass(frozen=True)
class CapturedFrame:
    seq: int                             # compteur monotone du backend
    frame: FrameLike
    window: WindowIdentity
    cursor: CursorState
    captured_at: float                   # monotonic, pris juste avant la copie des pixels
    captured_wall: float

class FrameSource(Protocol):             # runtime/ : seule couche qui touche Win32
    def grab(self, *, not_before: float = 0.0) -> CapturedFrame: ...   # rejette toute trame antérieure à la barrière
    def guard(self) -> None: ...         # arrêt d'urgence + identité/focus de la fenêtre
```

### 1.3 Lectures

```python
class Interface(Enum):
    WORLD; INVENTORY; CHEST; FURNACE; CRAFTING; BED; PAUSE; CHAT; OTHER_SCREEN; UNKNOWN   # défini dans screen_observation.py

@dataclass(frozen=True)
class SlotReading:
    index: int
    center: tuple[int, int]              # pixels client, pour le clic (E6)
    item: Field[str | None]              # identifiant "minecraft:..." ; None valide = case vide
    count: Field[int | None]

@dataclass(frozen=True)
class MenuReading:
    kind: Field[Interface]               # géométrie d'abord, titre en recoupement (voir 2.2)
    title: Field[str | None]
    slots: tuple[SlotReading, ...]       # conteneur d'abord, puis 36 cases du joueur, indices contigus
    cursor_empty: Field[bool]
    progress: Field[float | None] = None # four : flèche et flamme
    fingerprint: str = ""                # type + géométrie + échelle, stable tant que le même menu reste ouvert
    open_chest: Field[tuple[int, int, int] | None] = NOT_READ          # DERIVED, déduit de F3 (2.3)
    open_chest_partner: Field[tuple[int, int, int] | None] = NOT_READ  # DERIVED ; None valide = coffre simple

@dataclass(frozen=True)
class WorldReading:                      # F3 et HUD
    position: Field[tuple[float, float, float]]
    yaw: Field[float]; pitch: Field[float]
    dimension: Field[str]
    target_block: Field[tuple[int, int, int] | None]
    target_type: Field[str | None]       # "chest", "bed"... d'après l'identifiant de bloc de F3
    stationary: Field[bool]              # DERIVED : deux trames espacées, mêmes valeurs
    empty_hands: Field[bool]             # DERIVED : case sélectionnée de la barre rapide + case de la main secondaire
    phase: Field[str]                    # "jour" | "nuit" | inconnue (voir 1.6)
    day_tick: Field[int | None]       # DERIVED : estimation par compteur (voir 1.6), jamais lu à l'écran
    target_chest_partner: Field[tuple[int, int, int] | None]   # DERIVED de F3 ; None valide = coffre simple

@dataclass(frozen=True)
class ScreenObservation:
    session_id: str                      # voir 1.4
    seq: int                             # devient Observation.tick
    captured_at: float                   # trame la plus ancienne dont dépend un champ de sécurité
    window: WindowIdentity
    profile_fingerprint: str             # ClientProfile (section 3)
    world: WorldReading
    menu: MenuReading | None
    problems: tuple[Problem, ...]        # (code, champ, détail) lisibles par la manageuse
    interface: Field[Interface]          # interface ouverte, y compris WORLD (vue de jeu)
    def to_engine(self, *, now=None, max_age=MAX_AGE) -> "engine.Observation": ...   # voir 2.3 et 1.7
```

### 1.4 Lien fenêtre / session / monde / dimension

- **Fenêtre** : `WindowIdentity` est vérifiée à chaque capture (`hwnd`, `pid`, rectangle client, premier plan). Un changement impose une nouvelle session, comme `verify_observed` l'exige déjà pour `window`, `pid`, `hwnd`.
- **Session** : `session_id = "scr-<pid>-<hwnd>-<uuid de lancement>"`. Une **époque** change l'identifiant : changement de dimension, saut de position supérieur à ce que permet la vitesse maximale, écran de chargement ou de titre vu entre deux observations, nouvelle empreinte de profil. Comme le moteur refuse un `session_id` différent, une nouvelle époque impose la réinitialisation prévue pour une reconnexion.
- **Monde** : l'écran n'identifie pas le monde. L'identifiant vient de la session (`--world`, préfixe `screen.` dans la mémoire, comme `forge.` et `simulation.`). Le titre de fenêtre, s'il indique solo ou multijoueur, n'est qu'un indice facultatif, jamais une condition.
- **Dimension** : lue dans F3 (ligne à qualifier). Inconnue ⇒ `MASKED`, et `check_state` refuse.

### 1.5 États illisible, périmé, incohérent

L'API a deux niveaux, pour respecter le contrat existant (`Engine.observe` reçoit une observation exploitable **ou** une `Uncertain`) :

| Appel | Comportement |
| --- | --- |
| `observe()` (contrat `Engine`) | Retourne une `Observation` seulement si tous les champs requis par les capacités actives sont `OK` ; sinon lève `Uncertain` avec un code (`unreadable`, `stale`, `inconsistent`, `masked`). |
| `observe_report()` (diagnostic, manageuse, journal) | Retourne toujours la `ScreenObservation` complète avec ses `problems`. Aucune action n'en découle. |

- **Illisible** : un seul glyphe ambigu rend la **ligne** entière `UNREADABLE`. Un emplacement d'inventaire ambigu rend `chest_slots` entier `None` (jamais `None` pour une case : ce serait « vide »).
- **Périmé** : âge > seuil, trame antérieure à la barrière, compteur `seq` qui n'avance pas, ou capture noire/uniforme (déjà détectée par `Observer.snapshot`).
- **Incohérent** : `Block` ≠ partie entière de `XYZ`, `Facing` en désaccord avec le lacet, vitesse impossible entre deux observations, dimension qui change sans époque, fenêtre déplacée pendant la capture.

### 1.6 Phase jour/nuit et compteur (décision Q4)

Aucune lecture écran directe et fiable de l'heure n'est connue (à qualifier). La phase combine deux sources indépendantes :

- **Déduction visuelle prudente** : ciel et luminosité de la vue, seuils à qualifier sur l'instance de référence ; elle ne produit que `jour`, `nuit` ou inconnue (jamais de tick).
- **Estimation par compteur** (`day_tick`, `DERIVED`) : un réveil observé après un sommeil réussi fixe le tick 0. Un jour vaut 24 000 ticks (20 min à 20 TPS). Le seuil indicatif du sommeil par temps clair est d'environ 12 542 ticks (10 min 27 s après le réveil), à qualifier. Le compteur avance sur une suite de vues compatibles avec le jeu en cours au premier plan. Une pause ou une rupture dans la suite annule le recalage. La confiance décroît avec le temps écoulé depuis le réveil.
- **Causes de dérive à documenter** : TPS du serveur < 20, autres joueurs qui dorment, commandes `/time`, orage qui permet de dormir.
- **Concordance** : la phase reste inconnue jusqu'à ce que le visuel et le compteur concordent. Le sommeil nécessite une nuit confirmée avant l'action. Un clic droit sur un lit de jour déplace le point de réapparition, ce qui interdit de tester le lit par interaction.
- **Heure exacte en solo** : l'écran n'affiche pas l'heure ; en solo, `ScreenControl.sync_day_from_save` la lit dans `level.dat` pendant une pause (base `level_dat` de `DayClock`, voir [fabrication-cuisson.md](fabrication-cuisson.md)). Sur serveur, aucune source.
- **Phase inconnue** : les règles de chaque action déterminent si l'heure est une précondition. La position, la dimension, la zone, la vue et les autres éléments requis restent contrôlés.

### 1.7 Règles figées par le lot 0 (`ScreenObservation.to_engine`)

`to_engine` lève `ScreenUncertain` (sous-classe d'`Uncertain`, avec `code` ∈ {`unreadable`, `masked`, `stale`, `inconsistent`} et `names`) ; le code est celui du pire champ (gravité : `inconsistent` > `stale` > `unreadable` > `masked`). Tout `Problem` de code `inconsistent` ou `stale` bloque d'emblée.

- **Interface et menu** : `interface` est exigé `OK` et différent d'`UNKNOWN`. `WORLD` exige `menu=None` ; `CHEST` exige un menu ; `MenuReading.kind` doit concorder avec `interface`, sinon refus `inconsistent`. Les autres interfaces avec menu (inventaire, four, établi, lit) sont acceptées avec `screen = "autre"` (`"lit"` pour `BED`) et `chest_slots`/`player_slots` à `None`.
- **Refus voulu des écrans sans menu** : toute interface autre que `WORLD` sans menu (pause, mort, chat…) est refusée par `to_engine` : aucune action n'a lieu dans ces écrans. Le code de refus actuel est `inconsistent` (présence du menu incohérente avec l'interface). Il décrit mal ce cas, qui n'est pas une incohérence de lecture mais un écran non pris en charge ; `masked` ou un code dédié serait plus parlant pour la manageuse. À trancher en L7 ; le refus, lui, ne change pas.
- **Découpe des cases (`CHEST`)** : indices contigus `0..n-1`, 27 ou 54 cases de conteneur puis 36 cases du joueur ; sinon `inconsistent`. Centres entiers, distincts, dans la fenêtre. Une case non validée rend tout son groupe `None` (jamais une case `None` isolée).
- **Piles** : pile non annotée (aucune quantité affichée) ⇒ `count = 1` (à respecter par L4) ; case vide ⇒ `item = None` et `count` `None` ou 0.
- **Lecture d'une quantité sur son icône** (`TemplateGlyphReader.read_over_artwork`, cases de menu) : le client dessine l'icône, puis l'ombre, puis le chiffre ; les texels clairs de l'icône peuvent donc avoir la couleur du texte. Un chiffre n'est accepté que prouvé : encre (couleur du texte) dont la cellule d'ombre portée est de la couleur de l'ombre, texte terminé exactement à la colonne 18 de la case, **empreinte entière** (encre et ombre) concordante, toute l'encre prouvée comprise dans cette empreinte. Un pixel clair hors empreinte, ou dans une cellule non uniforme (rendu 3D), appartient à l'icône. Encre prouvée sans lecture complète (glyphe partiel ou masqué, inconnu) ⇒ illisible ; plusieurs lectures ⇒ illisible ; aucune encre prouvée ⇒ `count = 1`, sauf si au moins 4 pixels de la couleur de l'ombre subsistent (`shadow_guard`) ⇒ illisible. La quantité d'une pile **portée** reste lue sans cette tolérance. Limite : un chiffre de tête entièrement recouvert, sans aucun résidu, n'est pas détectable (comme avant).
- **Coffre** : `open_chest`/`open_chest_partner` (qualité `DERIVED`) inconnus ⇒ `open_chest = None` (le moteur n'offre pas `transfer_exact`), sans refus. Taille du menu incompatible avec la présence d'un partenaire (27 ≠ simple, 54 ≠ double) ⇒ `inconsistent`. Coffre **visé** (`target_type == "chest"`) dont `target_chest_partner` n'est pas validé ⇒ refus `masked`.
- **Phase** : `to_engine` transmet `jour` ou `nuit` si la phase est lisible, sinon une phase inconnue. Les actions dont la précondition dépend de l'heure exigent toujours la preuve correspondante.
- **Métadonnées** : `menu_revision` vaut 0 (constant) quand un menu est ouvert ; `integrated` est toujours `False` ; `cursor_empty` inconnu ⇒ `False` ; `provenance = {champ: [source, confiance]}` (clés triées, sans âge ni horodatage). `day_tick` hors `0..23999` ou non entier est ignoré (`None`).
- **Péremption** : champ dont `captured_at` précède celui de l'observation ⇒ `stale` ; âge > `max_age` (si `now` est fourni) ⇒ `stale` ; fenêtre réduite ⇒ `masked`.

### 1.8 Précisions apportées par les lots L1, L2 et L6 (simulation)

- **L1** (`runtime/screen_source.py`) : `Win32FrameSource(DesktopApi(Windows()), hwnd)` ; fenêtre de référence fixée à la construction (`accept_current_window()` pour un redimensionnement voulu) ; premier plan exigé ; arrêt vérifié avant, après et pendant l'attente de la barrière ; aucune trame partielle. Test sur fenêtre témoin seulement avec `MINECRAFTIA_WINDOW_TESTS=1`.
- **L2** (`screen_profile.py`, `runtime/client_files.py`) : Minecraft (GLFW) désigne les touches par leur **position physique** (noms de la disposition US) : le scancode envoyé ne dépend pas de la disposition Windows, qui sert de garde-fou et de libellé (à qualifier sur AZERTY). **F3 n'est pas un raccourci d'`options.txt`** en vanilla : touche physique fixe ; un client qui la déplacerait se configure (précision de la décision Q3). Version et chargeur ne sont pas dans `options.txt` : fournis par la configuration ou une détection ultérieure, sinon motif `unknown_format`.
- **L6** (`screen_policy.py`) : `click_permission` exige en plus, en mots-clés, `profile`, `current_window`, `confirmations` (une `ClickConfirmation` par trame) et `target` (`ClickTarget` avec la vignette) : à produire par L7. Titres standard de coffre par défaut en anglais et en français : à dériver du fichier de langue du client en L8, avec la clé de liste blanche. L3/L7 doivent émettre un `Problem` `reduced_debug_info` explicite pour le distinguer de `f3_closed`.

### 1.9 Précisions apportées par le lot L3 (simulation)

- `screen_text.py` : `TemplateGlyphReader` (gabarits exacts avec numpy, échelle entière, couleurs du texte et de l'ombre réglables par `TextStyle`) ; toute ambiguïté, double lecture, zone recouverte ou pixel hors grille donne UNREADABLE. `font_from_glyph_sheet` construit la police depuis une feuille `ascii.png` déjà décodée ; `runtime/client_files.py` décode le PNG (Pillow depuis le 2026-12-18, après une vérification maison des blocs et des sommes de contrôle) en lecture seule, fichier ou entrée d'archive.
- `screen_f3.py` : `read_f3` produit un `F3Reading` (état CLOSED, OPEN, REDUCED, UNKNOWN ; `Problem` `f3_closed` ou `reduced_debug_info` explicites). Formats (`F3Format`), géométrie (`F3Geometry`, deux colonnes) et recoupements (`F3Checks`) remplaçables : les valeurs par défaut sont des hypothèses à qualifier sur 1.20.6. Recoupement du bloc visé avec la position et le regard **actif par défaut**, portée maximale `F3_TARGET_RANGE`, 20 blocs, celle de l'affichage F3 et non la portée d'interaction (relevée de 6,0 après l'essai 10.57 ; réglable pour un client moddé).
- Ouverture de F3 : `decide_f3_open` n'appuie que si F3 est fermé de façon certaine et que le profil ne porte ni `unknown_keys` ni `unreadable_scale` ni `reducedDebugInfo` ; `unknown_format` seul ne bloque pas (F3 sert à lire la version). `verify_f3_opened` exige une trame distincte et postérieure montrant F3 ouvert. Aucune entrée n'est envoyée par ce lot.
- Non produit : `target_chest_partner` (moitié d'un double coffre), à dériver des propriétés du bloc visé une fois le format qualifié ; d'ici là `to_engine` refuse un coffre visé.
- Mesure : lecture complète de F3 en ~21 ms sur une trame simulée 1920×1080.

### 1.10 Précisions apportées par les lots L4 et L5 (simulation)

- **L4** (`screen_layout.py`, `screen_menus.py`) : `read_interface(...) -> InterfaceReading` reconnaît coffre simple et double, inventaire, établi, four, lit, pause, mort (`OTHER_SCREEN`, `label="death"`), chat et vue de jeu, par la géométrie d'abord (biseau des cases) ; géométrie non standard ⇒ `UNKNOWN` + `geometry_not_standard`. Écart conteneur → inventaire du coffre : 13 px d'interface (`CONTAINER_GAP`, réglable, à qualifier). Une case non vérifiée ou masquée (survol, objet porté) est inconnue, jamais vide.
- **À reprendre en L7 :**
  1. Lecture complète des cases seulement curseur garé hors des cases (`InterfaceReading.parking_point`) ; sinon `chest_slots` reste inconnu et `transfer_exact` n'est pas offert.
  2. Les vignettes changent au survol : `ClickTarget` se construit depuis une trame survolée et se compare à des trames survolées. La garde du clic ne couvre donc pas encore un changement de contenu entre la lecture garée et le survol : **à fermer en L7** (par exemple, relire la case garée juste après le clic, ou comparer l'icône hors zone de surbrillance).
  3. `to_engine` ne vérifie pas les titres : L7 appelle `menu_acceptance` (Q10) avant d'exposer les cases d'un coffre.
  4. Écran du lit : `cursor_empty` inconnu, `close` retiré par le masque ; à revoir si une mission l'exige.
- **L5** (`screen_icons.py`, `runtime/icon_store.py`) : `FingerprintIconReader` par empreintes exactes (zones de quantité et de durabilité neutralisées) ; inconnue ou en collision ⇒ illisible. Apprentissage par survol (`plan_hovers`, `learn_from_hover`) avec nom d'infobulle et fichier de langue du client lus en lecture seule ; calibration JSON locale sous `reports/`, liée au profil client, à l'échelle et à la géométrie, écrite de façon atomique. **Objets enchantés toujours inconnus** (reflet animé) : seuls leurs transferts sont bloqués.

### 1.11 Précisions apportées par le lot L7 (simulation)

- Chaîne complète : trame → `read_screen` (`screen_reader.py`) → `ScreenObservation` → `to_engine()` → `Engine` via `ScreenAdapter` (`screen_adapter.py` ; `capabilities` dynamique, `context()` JSON, `qualification="screen_unqualified"`, `execute` refusé tant qu'E6 n'existe pas). Câblage réel par injection dans `runtime/screen_observer.py` (`build_screen_observer`). Observation complète ~165–206 ms à 1920×1080 en simulation.
- **Garde du clic, faille fermée** : séquence exigée `lecture garée P0 < survol < relecture garée < survol < appui` ; vignettes survolées égales entre elles, vignettes garées égales à celle de P0, sinon `CONTENT_CHANGED` ; relecture absente ou mal placée ⇒ `PARKED_RECHECK_MISSING`. `ScreenPolicy.require_parked_recheck=True` par défaut. Résiduel documenté : contenu qui change puis revient à l'identique entre deux trames ; atténué par le contrôle exact des quantités avant/après transfert.
- Écrans sans menu (pause, mort, chat) : `to_engine` lève `unsupported_interface` (remplace `inconsistent` du lot 0 pour ces écrans).
- Lecture des cases curseur garé : `needs_parking`, `parking_point`, `Problem("cursor_not_parked")` ; l'adaptateur ne déplace jamais le curseur de lui-même (rappel `parker` injecté, à brancher sur le circuit d'entrées d'E6).
- `menu_acceptance` (Q10) appliqué avant d'exposer les cases ; refus ⇒ interface `UNKNOWN` avec le motif.
- Dérivations : `open_chest` depuis le bloc visé (immobile, ≤ 5 s), `empty_hands` en menu depuis la dernière vue de jeu, `target_chest_partner` depuis les propriétés `facing`/`type` de F3 (hypothèse à qualifier). Rupture de continuité ⇒ nouvelle époque de session.
- Phase : `PhaseSource` injectée ; sans elle, `to_engine` refuse jusqu'à L9.

### 1.12 Précisions apportées par le lot L8 (simulation)

- Configuration : clé facultative `screen` (`instance_dir`, `plugin_titles`, `version`, `loader`, chemins de police et de langue, `assets_dir`/`assets_index`), validée par `Config.load` mais hors de `Config` pour que `asdict(config)`, `context.permissions` et les reçus Forge restent identiques (depuis, seul le champ additif `require_day` s’y ajoute, voir execution-ecran.md 10.5) ; chaque consommateur la lit par `load_screen_config`.
- Titres standard de coffre lus dans le fichier de langue (`container.chest`, `container.chestDouble`) ; valeurs codées en dur réduites à un repli `FALLBACK_STANDARD_TITLES` signalé par un `Problem`.
- Protocole v1 : `context.observation` présent seulement si le backend fournit `observation_context()` (backend écran) ; simulation et Forge inchangés. Avant toute lecture : `observed: false`, `observe_only`.
- Mémoire : `metadata.provenance` validé à l'enregistrement s'il est présent ; anciens instantanés relus sans changement.
- CLI : `mc.py observe --config … [--hwnd] [--wait]` en lecture seule (`read_only: true`, `inputs_sent: 0`). Calibration d'icônes lue sous `reports/screen/`. Sans source de phase (L9), toutes les capacités restent retirées.

### 1.13 Première qualification en jeu (Minecraft 1.20.6 vanilla, solo, instance FTB, 2026-12-12)

Lecture seule, plus trois entrées envoyées à la main avec l'accord explicite du joueur (Échap pour quitter la pause, F3, léger mouvement de souris vers le bas). Captures et mesures dans `captures/` (non versionné).

- **Confirmé :** détection de fenêtre (`javaw.exe`, `GLFW30`, exécutable lisible) ; échelle d'interface 4 lue dans `options.txt` ; raccourcis physiques (WASD affichés ZQSD sur AZERTY) ; police construite depuis `ascii.png` du jar (PNG 1 bit à palette, décodeur étendu) ; menu pause reconnu ; F3 lu sur la capture : position, lacet/tangage, dimension, bloc visé, version et chargeur, recoupements actifs ; écrans `f3_closed` et pause correctement refusés.
- **Corrigé d'après la mesure :** texte F3 (221,221,221) sans ombre sur fond gris translucide (alpha ≈ 0,56), soulignement de `Targeted Block`, accents rouge/vert (`false`/`true`) ; coupure adaptative des deux colonnes F3 (une ligne longue comme `Facing … north …` n'est plus tronquée) ; boutons de menu texturés (fond 111 ± 16, hauteur ≥ 12, largeur ≥ 90) ; texte des menus (252,252,252) avec ombre (62,62,62) ; `Windows.focus` réessaie par `AttachThreadInput`.
- **Constaté :** avec `pauseOnLostFocus:true`, le jeu en solo est en pause dès qu'il perd le premier plan, et seul Échap la lève : l'exécution (E6) devra savoir quitter l'écran de pause par une action bornée et vérifiée. Une bulle de tutoriel peut recouvrir le haut de la colonne droite de F3.
- **Corrigé ensuite (même jour, sur les captures enregistrées) :** barre d'objets mesurée (position `ceil` du jeu, fond translucide olive, repère de sélection noir/clair, cadre de main secondaire dessiné seulement si elle porte un objet) : `empty_hands = True` validé sur les captures réelles (confiance 0,85) ; texte F3 près de la barre ⇒ illisible. Bulles (`find_toasts`, pourtour noir pur) : une absence de `Targeted Block` sous une bulle donne `UNREADABLE` au lieu de « rien n'est visé ».
- **Reste non mesuré :** objet tenu en main (aucune capture) ; un objet très sombre dans la case choisie peut rester dans la bande de couleur d'une case vide (risque de faux « mains vides ») ; surcouches autres que F3 et les bulles connues ; couleur `true` estimée ; interfaces de coffre, icônes et autres échelles (décor de test non installé).

### 1.14 Lot L9 (simulation)

- Deux trames successives doivent montrer les mêmes indices de ciel. Le lecteur cherche un dégradé de ciel bleu clair de jour ou un fond bleu sombre parsemé de points lumineux de nuit. Il limite cette lecture à l'Overworld et traite le ciel masqué ou ambigu comme inconnu.
- Le compteur part d'une séquence continue où le lecteur observe un lit visé (ciel non diurne), l'écran du lit (bouton unique centré en bas et barre de saisie, mesurée avec un seuil de luminosité abaissé de nuit) pendant au moins 3 s, puis la vue de jeu à proximité, un ciel de jour devant être vu dans les 20 s suivant la sortie du lit ; le réveil est daté de la sortie du lit. Détail et limites : [fabrication-cuisson.md](fabrication-cuisson.md#reconnaissance-du-sommeil-réel-essai-en-jeu-du-2026-12-15-corrigé-en-simulation-et-par-rejeu). Un changement de contexte, une interruption de capture ou un écran de pause invalide le recalage. Faute de mesure du TPS, l'estimation repose sur 20 ticks par seconde, avec une marge autour des transitions et une expiration au bout d'un cycle. Les couleurs, les durées, la dérive et les effets de la météo restent à qualifier.
- `check_state` accepte une phase inconnue. La fermeture d'un coffre, la rotation sur place et l'approche ou la visée du lit restent admissibles si leurs autres préconditions passent. L'approche, la visée et l'ouverture d'un coffre ainsi que le transfert exigent le jour. Le pas assisté exige une phase connue pour appliquer la priorité du lit. La vérification d'un effet peut aboutir si ses preuves restent lisibles alors que le ciel est masqué après l'action.
- Un appel ponctuel de `mc.py observe` n'établit aucun réveil de référence. L'exécution du backend écran relève d'E6. Une qualification devra vérifier que la continuité et la lecture du ciel restent possibles avec les réglages effectifs du client, notamment pendant l'ouverture d'un coffre et au réveil.

### 1.15 Préparation du décor de qualification (2026-12-12)

La sauvegarde `MinecraftIA-Qualification` a été restaurée et un coffre simple, un coffre double et un lit rouge y ont été installés. Les trois éléments ont été vérifiés visuellement sur Minecraft 1.20.6 vanilla en solo, puis le monde a été enregistré et quitté. La sauvegarde décorée a été figée avec l’accord du joueur et sert désormais de référence pour les essais.

### 1.16 Essai des coffres, des icônes et de la barre (2026-12-12)

Minecraft 1.20.6 vanilla, solo FTB, référence décorée restaurée, captures GDI natives 2752 × 1104, échelle d’interface automatique effective 4, interface `en_us`. L’opérateur a visé et ouvert les deux coffres, préparé les piles et stationné le pointeur. Le backend `mc.py observe` a produit 17 rapports en lecture seule. Captures et rapports bruts sous `captures/qualification-coffres/`, diagnostics hors jeu sous `reports/qualification-coffres/`, dans des dossiers ignorés par Git.

- **F3 en vue de jeu** — `observe` a lu les visées de coffre simple et double. Le coffre simple a été lu sans partenaire. La relecture du journal de pose confirme que le partenaire de la moitié droite orientée nord est à l’ouest. Le lecteur de l’essai pointait à l’est.
- **Interfaces** — `Chest` (27 cases) et `Large Chest` (54 cases) visibles avec et sans F3. Les 12 rapports de coffre refusent le menu (`plugin_menu_unknown`, verdict `masked`) et ne publient aucun inventaire. Hors jeu, la géométrie brute reconnaît les deux types, mais l’ancre horizontale se décale d’une colonne (18 px GUI) sur les vues curseur garé avec F3. Ce décalage place le titre hors de sa zone de lecture et compromet les positions de cases.
- **Quantités et icônes en diagnostic hors jeu** — Un gabarit et des couleurs mesurés, injectés localement, lisent les titres sur les 8 trames garées et les 20 quantités attendues (16, 7 ou 1). Certains cadres restent illisibles. Les 3 tentatives d’apprentissage automatique échouent à lire le début de l’infobulle dans des zones dont les pixels sont altérés. Avec deux empreintes étiquetées manuellement, la comparaison réussit sur 10 piles de quatre captures distinctes de l’apprentissage (8 de charbon, 2 de torche). Ces mesures portent sur le diagnostic local et ne qualifient pas le lecteur livré.
- **Barre** — Lecture correcte des mains vides (`empty_hands = true`). Faux « mains vides » avec un charbon seul en main principale (`true`, confiance 0,85). Avec le charbon et une torche en main secondaire, `empty_hands = false` grâce au cadre de la main secondaire. La main principale reste lue vide. La sortie ne suffit donc pas à établir que les mains sont vides.

### 1.17 Corrections rejouées sur les captures (2026-12-12)

- **Barre** — Quand les couleurs restent compatibles avec la case vide, le lecteur cherche des contours alignés sur les pixels d’interface avant de conclure. Le charbon seul de la capture devient `UNREADABLE`. Le témoin mains vides reste `true`, et la torche en main secondaire suffit toujours à établir `false`. À l’échelle 1, le lecteur laisse la main principale inconnue si la couleur ne prouve pas une occupation. Un objet dont le rendu se confond avec le fond peut encore échapper à ces contrôles.
- **Moitié du coffre double** — La moitié droite orientée nord observée a son partenaire à l’ouest. Le défaut effectue maintenant une rotation antihoraire pour `right` et la rotation inverse pour `left`. Le partenaire calculé sur la capture concorde avec le journal de pose.
- **Ancrage et titres** — Le panneau du coffre est vérifié sur ses deux marges latérales. La première case et le titre utilisent les positions mesurées par rapport au panneau. Les centres des cases sont corrects sur les douze captures. Le lecteur accepte les titres des huit vues avec pointeur garé. Il conserve le refus si une infobulle couvre la bande du titre, même si les glyphes d’un préfixe sont encore lisibles. Avec un pointeur garé simulé, les vingt quantités attendues sur ces vues sont lues. Des cadres restent inconnus sous les perturbations de teinte relevées sur les captures.
- **Infobulles** — Le profil mesuré du texte commun accepte les teintes relevées si chaque cellule reste identifiable et si le cadre, la silhouette complète et l’ombre concordent. Les quatre triplets garé–survol–garé ont permis de lire `Coal` ou `Torch` et de reconnaître à nouveau l’icône, avec une zone d’infobulle repérée à la main. Une calibration issue de deux triplets retrouve les dix piles attendues sur quatre captures distinctes. Le repérage automatique de la zone et le stationnement du pointeur demeurent à qualifier.

Ces résultats proviennent d’une relecture hors jeu. L’état réel du curseur n’est pas enregistré dans les PNG, et F3 reste illisible derrière le panneau de coffre assombri. Une lecture de titre ou de cases ne suffit donc pas à établir l’identité du coffre ouvert pour le moteur ni à autoriser un transfert.

### 1.18 Requalification en direct (2026-12-12)

Essai sur `d7f5e33`, Minecraft Java 1.20.6 vanilla en solo via FTB, sur la référence décorée restaurée. Les 17 rafales GDI natives (34 trames, 2752 × 1104, échelle effective 4) proviennent du parcours `observe` en lecture seule. Le harnais local enregistre l’état du curseur Win32 de chaque trame. L’opérateur a utilisé la molette pour positionner le curseur dans les interfaces, sans porter de pile. Les données restent sous `captures/requalification-coffres/` et `reports/requalification-coffres/`.

- **Barre et visées** — En direct, `empty_hands` donne `true` avec les mains vides, `UNREADABLE` avec le charbon seul, puis `false` avec la torche en main secondaire. Le curseur Win32 est masqué dans ces vues de jeu. Les deux visées F3 de coffre sont acceptées, et le partenaire à l’ouest est confirmé pour la moitié droite orientée nord observée.
- **Titres et cases** — 8 des 12 vues de coffre publient `Chest` ou `Large Chest` et les 24 quantités attendues. Hors du panneau, tous les cadres sont retrouvés (63/63 pour le simple, 90/90 pour le double) et le curseur reste inconnu. Au centre du bandeau, 60/63 et 87/90 cadres sont vérifiés. Les deux vues près du point de stationnement calculé sont refusées (`geometry_not_standard`). Dans les deux vues de survol, l’infobulle masque une partie du titre et le menu reste refusé (`plugin_menu_unknown`).
- **Curseur réel et F3 en coffre** — Les six vues reconnues où le pointeur est dans le panneau signalent à tort une pile portée (`cursor_empty = false`). La flèche et le halo bleu visibles dans les pixels GDI suivent la position Win32 et recouvrent des zones utilisées pour lire le fond et les biseaux. La provenance du halo reste à établir. Dans les 12 vues de coffre, F3 est classé fermé alors que ses lignes assombries sont encore visibles. Le moteur refuse ces vues et le catalogue ne propose aucune action.
- **Infobulles hors jeu** — Deux séquences annotées avec confirmation opérateur d’un curseur vide et zone d’infobulle repérée à la main permettent d’apprendre `Coal` et `Torch`. La relecture identifie ensuite 12 piles sur 12 dans quatre captures distinctes. La preuve porte sur les glyphes et les empreintes. L’acquisition automatique de la zone et la preuve du curseur vide restent à établir.

### 1.19 Pointeur et F3 assombri sur les captures (2026-12-12)

- **Pointeur** — Un motif qui traverse la grille GUI dans la zone de la pile portée rend le curseur illisible. Des pixels étrangers alignés sur la grille exigent une icône reconnue ou une quantité affichée indépendante des cases avant de confirmer une pile portée. La quantité `1` déduite d’une absence de chiffre ne suffit pas. Le lecteur ne retire aucun pixel de la preuve de curseur vide.
- **Stationnement** — Quand une marge du bandeau supérieur est recouverte, le lecteur peut la vérifier dans une bande continue plus basse. Il conserve les contrôles du haut du panneau, des deux marges et du réseau des cases. La géométrie est retrouvée sur les 24 trames de coffre avec coordonnées Win32, dont les quatre prises près du stationnement calculé. Les 24 curseurs restent illisibles sur ces trames. Les quatre titres couverts au survol restent masqués.
- **F3 derrière les coffres** — Une seconde lecture est possible derrière une géométrie de coffre vérifiée. Elle exploite le gradient de gris mesuré sur la hauteur et exige des glyphes complets, un en-tête cohérent avec le profil et le recoupement de `XYZ` par `Block`. La position, la dimension, l’orientation et la visée sont relues sur les 12 rafales de coffre de l’essai. Une ligne de cible absente derrière le panneau reste inconnue. Sous un menu, une ligne coupée par le bord du panneau (et nulle autre cause) rend le bloc visé inconnu (`masked`) au lieu d’un refus de l’observation ; le texte de droite est ancré sur la largeur d’interface arrondie au-dessus (voir la section 10.31 d’`execution-ecran.md`).
- **Identité du coffre** — Une vue de coffre assombrie doit recouper la cible, le partenaire éventuel, la géométrie et la stabilité entre les deux trames avec la visée préalable. Les rafales de l’essai ont été acquises indépendamment. Elles ne prouvent donc pas l’identité du coffre ouvert pour le moteur. Le curseur illisible maintient le refus des actions qui exigent un curseur vide.

Les mesures portent sur le rejeu hors jeu des captures Minecraft 1.20.6 vanilla en solo. La lecture en direct, la preuve d’une pile réellement portée dans une trame native et la tenue du délai de capture restent à qualifier.

### 1.20 Requalification en direct du dernier lot (2026-12-12)

Minecraft Java 1.20.6 vanilla, solo, instance FTB, zone cliente 2752×1104, échelle 4, monde `MinecraftIA-Qualification` restauré depuis la référence décorée (empreintes SHA-256 identiques). Vingt rafales `observe` en lecture seule dans un seul observateur persistant, aucune entrée émise par le backend. Les entrées en jeu (touches, souris, clics, deux commandes d’opérateur `/give` de 16 charbons et d’une torche, le coffre de référence étant vide) ont été faites par le chef de projet en opérateur, avec l’autorisation du joueur. Captures, harnais et rapport dans les emplacements ignorés (`captures/requalification-2/`, `reports/requalification-2/`).

- **Lu :** F3 et visée des deux coffres (simple sans partenaire, moitié droite du double) ; titres « Chest » et « Large Chest » ; F3 assombri relu derrière le panneau sur les 12 rafales de menu (position, dimension, orientation, bloc visé, type, partenaire) ; identité du coffre ouvert publiée (dérivée, confiance 0,7) sur 14 des 16 rafales de menu ; curseur vide au point de stationnement (4 rafales sur 4, confiance 0,9) ; mains vides en vue de jeu.
- **Refusé comme prévu :** curseur pointeur hors du panneau (zone hors du fond de l’interface, une pile y serait indiscernable du décor) ; pile réellement portée au-dessus d’une case : illisible, jamais « vide » ; verdict `masked` dans le coffre double rouvert 11,7 s après la dernière vue de jeu (mains non reportables au-delà de 5 s).
- **Anomalie :** la mémoire de menu est conservée sans limite de durée tant que l’empreinte géométrique, la position et la dimension restent identiques ; à la réouverture du même coffre 50 s plus tard, charbon en main, l’observateur a publié des mains vides et l’identité du coffre périmées avec un verdict accepté.
- **Corrigé ensuite (même jour, en simulation et rejeu) :** la mémoire de menu porte l’instant de sa dernière confirmation ; au-delà de `max_open_gap` sans lecture qui la confirme, ou après une interface inconnue (pause, chat), elle est abandonnée et recalculée comme une nouvelle ouverture. Au rejeu, la réouverture à +50 s ne publie plus ni mains ni identité (verdict `masked`) ; visée puis ouverture rapide inchangées.
- **Délais :** lecture 489–982 ms (médiane 512), âge de la première trame 485–703 ms, sous la limite moteur de 1 500 ms ; `read_screen` 0,43–0,68 s.
- **Preuves manquantes :** objet dans la case choisie ou en main secondaire en vue de jeu ; pile portée au point de stationnement (lecture positive possible par la quantité hors case, à vérifier) ; aucun transfert qualifié.

**Essai complémentaire (même jour, code `b368e8e`, référence restaurée)** — douze rafales, mêmes conditions et même opérateur (deux `/give`).

- **Lu :** `empty_hands = False` établi en vue de jeu avec le charbon en case choisie (6 rafales sur 6) ; réouverture rapide du coffre double (2,9 s après la dernière vue de jeu) : identité et partenaire publiés, mains `False` reportées, curseur vide au stationnement, verdict accepté.
- **Refusé comme prévu :** pile de 16 charbons portée au point de stationnement : `cursor_empty` illisible, jamais « vide ».
- **Anomalie :** cette pile tombe dans le bandeau du titre (le point de stationnement est dans ce bandeau de 17 px) ; le test d’obscurcissement du titre la prend pour un recouvrement : titre `masked`, interface inconnue, mémoire de menu abandonnée, et le coffre reste masqué à la lecture suivante (faux refus, sûr mais bloquant).
- **Délais :** âge de la première trame 485–812 ms ; la première rafale a duré 1 515 ms, dont la construction de l’observateur et des imports à froid.
- **Corrigé ensuite (décision du joueur : stationnement maintenu dans le bandeau du titre ; simulation et rejeu) :** le test d’obscurcissement du titre ignore la zone de la pile flottante sauf à un pixel GUI de l’encre du titre ; une pile portée est prouvée par sa quantité lue hors de la zone de quantité d’une case, ou par une masse d’au moins 12 cellules GUI étrangères hors des cases (seuil de conception, à qualifier). Au rejeu : rafales d et e acceptées, `cursor_empty=False` puis `True`, identité publiée ; la première session reste identique. La pile stationnée touche le cadre haut de la rangée de cases (`PARK_OFFSET` inchangé).
- **Requalifié en direct (code `eedff50`, référence restaurée, mêmes conditions, deux `/give`) :** douze rafales, toutes acceptées. Au point de stationnement, 16 charbons portés puis une torche seule (sans quantité) lus `cursor_empty = False` ; après chaque pose, `True` ; titre « Chest » lu dans les huit vues de coffre ; identité du coffre simple publiée sur les huit ; mains occupées en vue de jeu. Âge de la première trame 500–828 ms.
- **Mains relues dans un coffre ouvert (simulation et rejeu) :** la case de la barre correspondant à la case choisie (index conservé en mémoire de session depuis la dernière vue de jeu) est relue dans le panneau. Mains vides reportées : maintenues seulement si cette case est relue vide ; occupée ⇒ `False` ; illisible ou index inconnu ⇒ non établi. Mains occupées reportées : jamais promues en vides, la main secondaire étant invisible dans un coffre. Au rejeu des trois sessions, verdicts inchangés et charbon en case choisie confirmé par la relecture.
- **Preuves manquantes :** objet posé dans la case choisie pendant l’ouverture, en direct ; main secondaire en menu et échange par sa touche ; seuil de 12 cellules hors du cas de la torche ; transfert.

### 1.21 Durée d'une lecture : profil hors jeu et réduction (2026-12-13)

En jeu (1.20.6 vanilla, 2752×1104, échelle 4, F3 ouvert), une opération `state` de `json --screen` prenait environ 0,75 s en vue de jeu, ce qui laissait trop peu de marge au budget de 1,5 s du moteur dès que `propose` relit l'écran. Le profil a été fait **hors jeu** : le chemin complet de `ScreenObserver.observe_report` rejoué sur des captures réelles de `captures/` (PNG 2752×1104 lus à la place de la capture Windows), source de trames simulée, instance et monde ignorés, gabarits du client actifs (`client_jar`). Aucune mesure en direct n'a été prise.

**Constats du profil.** Le temps d'une lecture n'était ni la résolution seule, ni des lectures répétées, ni une reconstruction à chaque `state` : le profil, la police, la politique des titres et les gabarits sont construits une fois (au branchement, puis à chaque changement de taille de fenêtre) ; une opération `state` de `serve_screen` ajoute à la lecture environ 10 ms (`Engine.state`, mémoire du monde, JSON). Le coût venait de balayages complets de la trame par numpy :

- les masques de couleur écrits `(pixels == couleur).all(axis=2)` (réduction d'un axe de longueur 3, ~44 ms par masque de toute la trame, contre ~8 ms canal par canal), répétés par le balayage de toutes les lignes de F3, la recherche de boutons et la recherche de cadres de case ;
- `slot_frames` : conversion de toute la trame en entiers 32 bits, deux sommes intégrales et cinq masques, y compris en vue de jeu où aucun menu n'existe ;
- `find_buttons` : masque de toute la trame ;
- `is_blank_frame` : maxima et minima sur deux axes de toute la trame ;
- le balayage de F3 assombri derrière un coffre : écarts en 16 bits et réductions sur deux axes à chaque ligne.

**Changements (lecture identique, vérifiée sur 89 captures réelles et des scènes aléatoires).**

- `src/minecraftia/screen_pixels.py` (nouveau) : masque de couleur canal par canal (même résultat que l'ancien, tolérances bornées comprises) et test d'écart `spread_exceeds` avec sortie rapide sur un échantillon.
- `screen_layout.slot_frames` : une grille d'échantillons `[::échelle, ::échelle]` écarte la trame quand aucun bord haut de case n'est possible (16 échantillons sombres consécutifs sur une ligne) et, sinon, borne la fenêtre où chercher ; le test complet des quatre bords reste celui d'avant, sur cette fenêtre.
- `screen_menus.find_buttons` : seules les lignes dont une colonne de sonde (multiple de la largeur minimale d'un bouton) a la couleur du fond sont analysées ; les lignes d'interruption du texte sont relues à la demande. `chat_bar` n'élargit plus que les pixels des quatre bords.
- `screen_reader.is_blank_frame`, `screen_text` (`_match`, `ink_columns`), `screen_f3.scan_dimmed_f3` : mêmes critères, formulations plus rapides.
- Inchangés : champs lus, qualités, nombre d'images de la rafale (2), refus, formats de configuration, de calibration et de mémoire, protocole v1.

**Mesures (médiane de 9 lectures, paire de trames réelles successives, machine de développement, hors capture Windows).** Les 30 ms de la rafale (`burst_gap`) sont comprises dans le total.

| Étape | Vue de jeu + F3, avant | après | Coffre double ouvert, avant | après |
|---|---|---|---|---|
| Interface (2 lectures : cases, boutons, chat) | 317 ms | 5 ms | 219 ms | 60 ms |
| F3 (2 balayages) | 341 ms | 69 ms | 260 ms | 52 ms |
| Trame vide ? | 83 ms | 0,1 ms | 95 ms | 0,1 ms |
| Phase jour/nuit | 13 ms | 12 ms | 9 ms | 9 ms |
| `observe_report` entier | 783 ms | 112 ms | 624 ms | 146 ms |

Le décodage d'un PNG de 2752×1104 (~26 ms) est fait une fois par trame de test et n'est pas compté. Sur les scènes synthétiques des tests : 1920×1080 coffre double 206 → ~50 ms ; 2752×1104 vue de jeu avec F3 (échelle 4) 499 → 20 ms ; 2752×1104 coffre double avec gabarits (échelle 3) 481 → 85 ms. La première lecture d'un processus n'est pas plus lente que les suivantes dans ces essais (imports ~0,3 s et branchement ~0,25 s, une fois, avant la première requête ; construction des gabarits sans cache 0,4 s de plus) : l'écart de la première lecture en jeu (1,6 à 1,9 s) n'est donc pas reproduit hors jeu.

**Tests.** `tests/test_screen_pixels.py` compare chaque chemin rapide à la formulation d'origine (cadres de case avec coins d'un autre dessin, boutons interrompus par du texte, leurres) ; `TestPerformance` de `tests/test_screen_reader.py` garde un budget de 0,2 s (vue de jeu) et 0,25 s (coffre avec gabarits) à 2752×1104, en médiane de 5 lectures : les deux échouent sur l'ancien code (0,5 s) et passent avec une marge d'un facteur 3 à 10.

**À mesurer en jeu.** La part de la capture Windows (GetDC, BitBlt, conversion BGRX → RVB, deux par lecture), non mesurable hors jeu ; la durée d'une lecture de bout en bout et de la première ; l'âge de la première trame (`captured_at` à l'envoi) dans `propose` ; les lectures avec une scène animée (moins de lignes de F3 identiques entre les deux trames, donc moins de réutilisation du cache de lignes : quelques dizaines de ms de plus attendues).

## 2. Découpage capture → lecture → état

```
runtime/ (Win32, rien de spécifique à Minecraft)         src/minecraftia/ (pur, testable sans fenêtre)
┌────────────────────────────┐   CapturedFrame   ┌─────────────────────────────────────────────┐
│ screen_source.py           │ ────────────────► │ client_profile  options.txt → ClientProfile │
│  capture GDI (win_capture) │                   │ screen_layout   échelle, régions, grilles   │
│  identité, DPI, curseur,   │                   │ screen_text     gabarits de glyphes (A)     │
│  barrière not_before, arrêt│                   │ screen_f3       lignes F3 → WorldReading    │
├────────────────────────────┤                   │ screen_menus    interface, cases, curseur   │
│ client_files.py            │ texte options.txt │ screen_reader   trames → ScreenObservation  │
│  localise et lit options.txt│ ───────────────► │ screen_adapter  → engine.Observation        │
├────────────────────────────┤                   │ screen_policy   masque de capacités, garde  │
│ screen_observer.py         │ ◄──────────────── │                  du clic (section 5)        │
│  ScreenObserver (backend)  │  Observation      └─────────────────────────────────────────────┘
└────────────────────────────┘
```

### 2.1 Frontière runtime / src

- **`runtime/`** : tout ce qui appelle Windows (capture, identité de fenêtre, `GetCursorInfo`, DPI, arrêt F8/fichier, lecture d'`options.txt` depuis le disque). Il réutilise `win_capture.Frame` et `Windows.client_box`/`guard_window`/`check_stop`, sans les modifier.
- **`src/minecraftia/`** : toute la logique de lecture et de décision, **sans import de `runtime`** (le sens des dépendances existant : `runtime` importe `minecraftia`). `FrameLike` est donc un protocole côté `src` que `Frame` satisfait structurellement. Une fonction pure `region(frame, rect)` remplace l'ajout d'un `crop` à `Frame`.
- **Raisons** : pouvoir tester toute la lecture avec des trames fictives (section 7) et remplacer le lecteur de texte ou d'icônes sans toucher à la plateforme.

### 2.2 Chaîne de lecture

1. **Capture** : une rafale de 2 trames espacées (quelques dizaines de ms) donne `stationary` et fournit le recoupement temporel. `captured_at` de l'observation = trame la plus ancienne dont dépend un champ de sécurité.
2. **Profil et échelle** (section 3) : région d'intérêt calculée, non codée en dur.
3. **Interface ouverte** : reconnaissance par **géométrie d'abord** (réseau régulier de cases au pas `18 × échelle`, nombre et disposition des cases, flèche ou grille de fabrication), **titre ensuite** comme recoupement. La géométrie est indépendante de la langue ; le titre protège contre un faux positif. Cas serveur : géométrie de coffre mais titre inconnu ⇒ `Interface.UNKNOWN`, aucune action (menu de boutique d'un plugin, par exemple).
4. **F3** : si la capture montre F3 fermé, l'outil peut l'ouvrir lui-même (décision Q3) : une seule touche, dont le raccourci est lu dans `options.txt`, puis vérification par une observation distincte ; même circuit de validation que les autres actions (arrêt, focus, relâchement). Les lignes attendues sont recadrées et lues par gabarits ; format validé champ par champ ; recoupement `XYZ`/`Block`/`Chunk`, `Facing`/lacet, ligne de version (« Minecraft 1.20.6 (…/vanilla) », à qualifier : version et chargeur lus sans configuration).
5. **HUD** : case sélectionnée et main secondaire (`empty_hands`), barre rapide.
6. **Cases** : icône (identifiant) et quantité (chiffres en bas à droite) ; curseur chargé = icône flottante au curseur.
7. **Assemblage** : `ScreenObservation`, contrôles de cohérence, puis `to_engine()`.

### 2.3 Raccord aux contrats existants

| Contrat existant | Comment l'écran le remplit |
| --- | --- |
| `state.Reading` (`position`, `yaw`, `pitch`, `dimension`, `phase`, `screen`, `stationary`, `empty_hands`, `target`, `day_tick`) | Valeurs `OK` validées puis copiées ; `screen` ∈ {`jeu`, `coffre`, `lit`} (`autre` comme dans l'adaptateur Forge pour les interfaces non prises en charge ; règles exactes en 1.7). Un champ obligatoire non `OK` fait lever `Uncertain` dans `observe()`. La phase et le compteur peuvent rester inconnus. |
| `engine.Observation` (`session_id`, `tick`, `captured_at`, `size`, `target_type`, `open_chest`, `chest_slots`, `player_slots`, `cursor_empty`, `metadata`) | `tick` = `seq` ; `size` = taille client ; `chest_slots`/`player_slots` = `None` si une case est illisible (le moteur lève « emplacements inconnus » via `counts`) ; `cursor_empty` = `False` si inconnu (le sens sûr). |
| `Observation.metadata` (clés lues par `same_evidence` et `verify_observed`) | `window`, `focused`, `hwnd`, `pid`, `integrated=False` (non applicable), `menu_id` et `menu_revision` dérivés de `MenuReading.fingerprint` (stables tant que le même menu reste ouvert), `menu_slot_centers` (réutilisé tel quel par la logique de clic de `forge_control.transfer_slot`), `target_chest_partner`, `open_chest_partner`. **Nouvelle clé additive** : `provenance` (`{champ: [source, confiance]}`), ignorée par le moteur actuel ; elle doit être **déterministe pour un tick donné** et JSON-sérialisable (pas d'âge ni de flottant non fini : voir la vérification de `memory.py` ci-dessous). |
| `open_chest` (exigé par `transfer_exact`) ; champs `MenuReading.open_chest`/`open_chest_partner` et `WorldReading.target_chest_partner` | **Non lisible à l'écran** (le titre dit « Coffre », pas où). `DERIVED` : bloc visé lu dans F3 juste avant l'ouverture, conservé tant que le même menu reste ouvert, joueur immobile. Moitié d'un double coffre : propriétés du bloc visé dans F3 (à qualifier). Sans F3 lisible, `open_chest` est inconnu et `transfer_exact` n'est pas offert. |
| `server_inventory_tick` (preuve serveur Forge) | Sans équivalent. Remplacé par une preuve de stabilité (section 4.2). |
| Backend `Engine` : `capabilities`, `capability_limits`, `qualification`, `observe`, `guard`, `validate`, `execute` | `ScreenObserver` fournit `observe`/`guard` et `capabilities` comme **propriété dynamique** : `Engine.permits` la relit à chaque appel, donc **aucun changement du moteur** pour le retrait de capacités. `qualification = "screen_unqualified"` jusqu'à qualification. `execute` revient à `ScreenControl` (E6), sur le modèle de `ForgeControl(reader, desktop, target)`. |
| `manager.context()` | Ajout **additif** d'une clé `observation` : profil client (empreinte, version, langue, échelle), qualité courante par champ, capacités retirées et motif. Aucun champ existant ne change (protocole v1) ; additif accepté sans migration (Q9), sous réserve de tests de compatibilité avec d'anciens clients dans le lot qui l'introduit. |
| `memory.remember` | Reçoit l'`Observation` comme aujourd'hui. Source `screen` : provenance et confiance restent dans `metadata`. **Vérifié dans `memory.py` (2026-12-11)** : `remember` sérialise `observation.public()` (donc `metadata` entier, via `asdict`) en JSON dans `snapshots.observation` ; `metadata` n'est ni une colonne, ni lu par `_facts`. L'ajout de `metadata.provenance` est donc **additif** : aucun changement de schéma SQLite, aucune migration, les bases existantes restent lisibles. Points d'attention pour les tests du lot qui l'introduit : (i) un même `tick` réenregistré avec une charge différente est refusé (« Observation modifiée pour le même tick ») ⇒ pas d'âge ni d'horodatage dans `provenance` ; (ii) `allow_nan=False` ⇒ confiances finies ; (iii) les tuples reviennent en listes à la relecture (`manager.verify_persisted_effect` relit `metadata` tel quel) ; (iv) relire d'anciens instantanés sans `provenance`. |

### 2.4 Arrêt et observation distincte après action

- **Arrêt** : `FrameSource.guard()` appelle `Windows.check_stop()` (F8, fichier d'arrêt) et `guard_window`. Il est invoqué avant chaque capture et entre chaque étape de lecture (borne ≤ 100 ms), donc un arrêt interrompt une lecture longue par `Stopped` (sous-classe d'`Uncertain`). Aucune entrée n'est jamais émise pendant une lecture.
- **Observation distincte** (invariant 3) : `Engine.confirm` exige `after.tick > before.tick` et `captured_at` non antérieur. `ScreenControl.execute` fixe une **barrière** `not_before = fin de l'entrée + délai de stabilisation` sur le `FrameSource`, qui rejette toute trame plus ancienne. Le `seq` augmente à chaque observation terminée. L'image seule ne prouve pas l'effet : `verify_observed` le vérifie par l'état lu, comme pour tout backend.
- **Budget d'âge** : `MAX_AGE` du moteur vaut 1,5 s et court depuis la capture. La lecture doit donc rester courte : traitement des seules régions d'intérêt, objectif ≤ 300 ms par observation, à mesurer à la qualification (profil hors jeu et réduction : section 1.21).
- **Limite connue** : fermeture puis réouverture du même menu entre deux observations indétectable à l'image ; seul le contrôle des quantités avant/après borne ce risque.

## 3. Ce qui est détecté ou configurable (rien de codé en dur)

`ClientProfile` est calculé au début de session et à chaque changement de fichier ou de fenêtre. `profile_fingerprint = hash(version, chargeur, langue, échelle effective, résolution, packs)` est la clé de tous les gabarits et calibrations.

| Élément | Détection | Repli si indisponible |
| --- | --- | --- |
| Résolution, DPI | `GetClientRect`, DPI par fenêtre ; recalculés à chaque capture | Capture refusée si le rectangle change pendant la lecture (existant). |
| Échelle d'interface | Réglage `guiScale` d'`options.txt` (0 = auto) + taille de fenêtre + `forceUnicodeFont`, calculés comme le client (plus grand entier tel que largeur/échelle ≥ 320 et hauteur/échelle ≥ 240 en auto, plafonné par le réglage). **Vérifiée par mesure** : largeur de la barre rapide (182 px × échelle, à qualifier). | Désaccord calcul/mesure ⇒ échelle `UNREADABLE`, aucune lecture d'interface. |
| Pack de ressources | `resourcePacks` d'`options.txt` entre dans l'empreinte | Pack inconnu ⇒ calibration à refaire (6.A). |
| Langue | `lang` d'`options.txt` | Reconnaissance par géométrie ; le titre devient un recoupement non bloquant si la langue est sans gabarits. |
| Version, chargeur | Première ligne de F3 (à qualifier) ou configuration | Champ `UNKNOWN`, profil de format F3 « inconnu » ⇒ pas de lecture F3. |
| Disposition clavier et raccourcis | `key_key.*` d'`options.txt` : identifiants de touches du client convertis en codes physiques par une table (remplace la table `KEYS` supposant les défauts). À qualifier sur AZERTY : sous Windows le client nomme les touches par position, donc `key.keyboard.w` est le code `0x11`, et c'est la lettre produite (Z) qui change. | Fichier introuvable ou illisible ⇒ raccourcis `UNKNOWN`, **aucune entrée de jeu** ; motif `unknown_keys` transmis à la manageuse, observation seule (Q5 ; les raccourcis par défaut ne sont jamais supposés). |
| Entrée brute, pause à la perte de focus, sensibilité, inversion, FOV | `rawMouseInput`, `pauseOnLostFocus`, `mouseSensitivity`, `invertYMouse`, `fov` ; **lus seulement, jamais écrits** | Valeurs inconnues transmises à la manageuse ; la pause à la perte de focus se détecte aussi à l'écran (menu de pause). |
| `reducedDebugInfo` | Option du fichier (réglage joueur) **et** indicateur serveur reçu à la connexion, **invisible dans le fichier** : seul F3 le révèle (lignes absentes) | Section 4. |
| Localisation d'`options.txt` | Configuration (`client.game_dir`) ou argument `--gameDir` de la ligne de commande du processus (lecture à qualifier). | Fichier absent ⇒ `unknown_keys`, observation seule (Q5). |

Remarques : le fichier d'options n'est réécrit par le client qu'à certains moments, donc il peut être en retard sur un réglage changé en cours de partie. Une observation cohérente à l'écran prime (échelle mesurée, menu de pause visible). Les profils calibrés sont locaux (`reports/` ou `config.local.json`), jamais versionnés.

## 4. Cas serveur

### 4.1 `reducedDebugInfo`

Quand il est actif (option ou serveur), F3 masque certaines lignes (position, bloc visé…, à qualifier). La lecture marque `position`, `target_block`, `target_type` en `MASKED`.

Conséquence avec le moteur **tel qu'il est** : `check_state` exige position, dimension et zone pour **toute** action, y compris `close`. Donc **aucune action n'est offerte** ; seule l'observation (interfaces, inventaires) reste utilisable pour la manageuse. C'est volontaire : la contrainte « rester dans la base » n'est pas vérifiable sans position, et une position estimée à l'aveugle ne serait pas une preuve. Une position par navigation à l'estime reste exclue. Décision du joueur (Q6) : observation seule, aucune action, et **pas de saisie de position par l'opérateur**.

### 4.2 Latence, synchronisation, autres joueurs

| Sujet | Proposition |
| --- | --- |
| Latence | Mesurée par effet : délai entre la fin d'une entrée et la première trame modifiée, médiane et p95 conservées par capacité. Le délai de stabilisation et le délai maximal avant `uncertain` en dérivent. Aucune valeur de ping n'est supposée lisible. |
| Prédiction cliente | Un transfert s'affiche d'abord côté client, le serveur peut ensuite refuser. Confirmation exigée : même résultat sur ≥ 2 trames séparées de plus de 2 × la latence mesurée. Preuve renforcée facultative : fermer et rouvrir le menu (coût : actions supplémentaires). La preuve retenue figure dans `capability_limits("transfer_exact")`. |
| Autres joueurs | Inobservable de façon fiable (noms au-dessus des têtes, liste des joueurs si la touche est maintenue). Statut `shared_world: unknown`, transmis à la manageuse. Le contrôle exact des quantités avant/après borne l'effet d'un autre joueur sur un coffre commun. |
| Règles du serveur | Menus personnalisés par plugin (géométrie de coffre, titre inconnu) ⇒ refus par défaut. **Liste blanche configurable de titres** (clé de configuration facultative, additive, Q10) : un titre listé n'est accepté que si la géométrie est celle d'un conteneur standard reconnu. Cadence minimale entre actions configurable. |

### 4.3 Information de la manageuse

`context.observation` (additif) liste, pour chaque capacité retirée : nom, **observation manquante**, **motif** (`reduced_debug_info`, `f3_closed`, `unreadable_scale`, `unknown_keys`…), et ce qui rétablirait la capacité. Le motif est recalculé à chaque `state`, donc une réouverture de F3 réinstalle les capacités sans redémarrage.

## 5. Garde du clic gauche (risque de la dette d'`etat.md`)

Hypothèse de départ : « Attaquer » reste lié au clic gauche (réglage du joueur, non modifié). Un clic parti dans le monde peut casser un bloc, frapper une entité ou un joueur.

### 5.1 Preuve qu'une interface attendue est ouverte

Toutes les conditions suivantes, **sur la même fenêtre** et **sans exception** :

1. **Capture récente** montrant le **type précis** attendu (`Interface.CHEST` avec géométrie et empreinte conformes, titre non contradictoire), et non « un écran avec curseur » : l'écran de mort, le menu de pause, le chat et un menu de plugin exposent aussi un curseur et des boutons dangereux (« Réapparaître », « Quitter »).
2. **Curseur du système visible** (`CursorState.showing`) et situé dans la case visée, elle-même dans le conteneur. Signal indépendant de l'image ; en jeu, le client masque et capture le curseur (à qualifier).
3. **Concordance sur ≥ 2 trames** (même `fingerprint`, mêmes centres de cases), et la **vignette de la case visée identique** entre la lecture et la trame de confirmation (pratique déjà utilisée par `Snapshot.patch` en mode assisté).
4. **Fenêtre inchangée** (identité, rectangle client, premier plan, pas de pause).
5. **Aucun clic hors des centres de cases** : jamais sur les boutons du menu (livre de recettes, etc.).

### 5.2 Seuil d'âge

Le `MAX_AGE` du moteur (1,5 s) est trop large pour un clic. Seuils de départ acceptés (Q7) : **≤ 250 ms** entre la trame de confirmation et l'appui (réglable, à qualifier), et vérification de `GetCursorInfo` **immédiatement avant** l'appui. Un appui par confirmation, maintien ≤ 80 ms, relâchement garanti dans un `finally` (circuit `release` existant).

### 5.3 Comportement si ambigu

Refus **sans entrée** (`code: precondition`), sans nouvelle tentative automatique : il faut une nouvelle observation. Si l'état change **après** l'appui (interface fermée entre la vérification et le clic), le bouton est relâché et le résultat est `uncertain` : action suspendue, réconciliation par lecture du bloc visé, de l'inventaire et de la barre rapide avant toute reprise.

### 5.4 Compléments

- **Résiduel non nul** : l'appui ne peut pas être atomique avec la vérification (quelques ms). Ce risque est documenté, mesuré à la qualification et réduit par les seuils ci-dessus, pas supprimé.
- **Aucun clic gauche dans le monde** tant qu'aucune capacité de destruction n'est autorisée par la session (`world_click_allowed = False` par défaut).
- **Clic droit dans le monde** (ouvrir, dormir) : même famille de preuves : bloc visé (type `chest`/`bed` lu dans F3) confirmé sur une trame ≤ 250 ms, mains vides.
- **Transfert par touche numérique : écarté par le joueur (Q8).** Aucune alternative sans clic gauche n'est offerte.
- La logique de décision est une **fonction pure** de `screen_policy` : `click_permission(observation, cursor, now, policy) -> (autorisé, motif)`, testable sans Windows.

## 6. Stratégie de lecture du texte et des icônes

**Décision Q1 : stratégie A + numpy (B1).** *Note du 2026-12-18 : Pillow est désormais utilisé pour décoder et écrire les PNG seulement (remplace le décodeur maison, règle des dépendances reconnues du 2026-12-17) ; la stratégie de lecture A reste inchangée.* `Pillow` n'est pas retenu ; les autres options B sont écartées pour l'instant. `numpy` accélère comparaisons et décodage sans changer la nature de A ; il sera épinglé dans `requirements.txt` lors du premier lot de code qui l'utilise (version à qualifier sur Python 3.12) et n'est **pas installé** à ce stade. Les protocoles `GlyphReader`/`IconReader` restent interchangeables, comme le moteur d'inférence : une option B écartée pourra être rediscutée sans toucher au reste.

### A. Gabarits, structure et empreintes (retenue ; bibliothèque standard, accélérée par numpy)

| Brique | Principe | Provenance | Avantages | Inconvénients |
| --- | --- | --- | --- | --- |
| A1. Gabarits de la police bitmap | Comparaison exacte de pixels sur des régions recadrées (texte F3 clair avec ombre, chiffres des quantités), échelle entière connue. Alphabet restreint : chiffres, `. - / : x`, lettres des lignes de F3. | Gabarits **construits localement** : (i) extraits **en lecture seule** (autorisé, Q2) de la police, du fichier de langue et des packs actifs du client, rien n'étant écrit dans l'instance (décodeur PNG de ~50 lignes avec `zlib`, déjà utilisé pour écrire) ; ou (ii) appris depuis une capture étiquetée par le joueur. Jamais versionnés (actifs Mojang). | Déterministe, rapide, sans modèle, rejet net en cas de doute. | Un gabarit par (police, échelle) ; police Unicode ou pack exotique non pris en charge (⇒ `UNREADABLE`) ; développement conséquent. |
| A2. Structure des menus | Détection du réseau de cases (pas `18 × échelle`) et de la disposition par type d'interface. | Aucun asset : géométrie et motif de biseau des cases. | Indépendant de la langue ; reconnaît les types d'interface. | Dépend du motif de biseau (packs modifiés ⇒ échec propre). |
| A3. Icônes par empreinte exacte | Empreinte de pixels de l'icône (hors zone de quantité et de barre de durabilité), à une échelle donnée. Les inconnues sont apprises : survol de la case (le curseur bouge, aucun clic), lecture du nom de l'infobulle par A1, correspondance nom → identifiant par le fichier de langue du client. Résultat stocké dans la calibration locale. | Fichiers du client, lus localement. | Sans dépendance ; réutilisable ; les objets modés s'apprennent. | Reflet de l'enchantement et rendu 3D des blocs à masquer ; longue phase d'apprentissage ; une icône jamais apprise reste `UNKNOWN` (bloque seulement les transferts de cet objet) ; l'infobulle modifie la disposition (à vérifier) ; l'option avancée F3+H est **exclue** car elle modifie un réglage du client. |

### B. Options avec dépendance (B1 retenue ; B2 à B6 écartées pour l'instant)

| Option | Provenance et licence | Apport | Inconvénients |
| --- | --- | --- | --- |
| B1. `numpy` (**retenue**, sans `Pillow`) | PyPI, licence permissive, roues Windows pour Python 3.12 | Accélère les comparaisons et le décodage ; ne change pas la nature de A | Dépendance de plus pour un gain de performance, pas de capacité nouvelle ; version à épingler et à qualifier. |
| B2. OCR intégré à Windows (`Windows.Media.Ocr`) | Composant Microsoft de Windows 10/11 ; accès par projection Python (PyPI) ou sous-processus PowerShell sans dépendance Python | Aucun modèle à télécharger | Conçu pour du texte imprimé, mauvais sur police bitmap à petite échelle (agrandissement nécessaire) ; dépend des langues installées ; non déterministe d'une version de Windows à l'autre ; ne lit pas les icônes. |
| B3. Tesseract | Apache 2.0, binaire séparé (installateurs communautaires) + enveloppe Python ; [guide de qualité](https://tesseract-ocr.github.io/tessdoc/ImproveQuality.html) déjà cité dans [control-windows.md](control-windows.md) | Liste blanche de caractères pour les nombres | Binaire externe ; prétraitement indispensable ; erreurs de signe ou de chiffre possibles et cohérentes d'une image à l'autre ; ne lit pas les icônes. |
| B4. OCR neuronal (RapidOCR/ONNX, EasyOCR, PaddleOCR) | PyPI, poids de modèle téléchargés | Meilleure tolérance au fond et à la police | Dépendances et poids lourds ; concurrence GPU avec le modèle local (cohabitation non mesurée, E1) ; moins déterministe. |
| B5. Modèle de vision local (via Ollama, comme E1) | Poids hors du dépôt | Nommer des icônes inconnues | VRAM partagée avec l'agent ; hallucinations sur les quantités ; ne doit pas être source unique d'une quantité. |
| B6. Identification des icônes inconnues par la manageuse (image fournie via JSON/MCP) | Aucune dépendance locale | Capacité de vision de la manageuse | Les captures contiennent coordonnées et inventaires : envoi hors machine, à autoriser par le joueur ; évolution du protocole (additive). |

Remarque de conception : quelle que soit l'option, la **validation de format et le recoupement** (sections 1.5 et 2.2) restent en code déterministe. Une lecture B ne contourne jamais ces contrôles.

### Dessin de l'objet (lecture de la barre rapide en vue de jeu)

Le fond de la barre est translucide : l'empreinte exacte (A3), prise sur le gris uni des menus, ne correspond jamais à un bloc rendu en 3D vu sur le monde. La calibration mémorise donc aussi, **en ajout** (clés `drawings` et `drawing_collisions`, absentes d'une calibration sans dessins ; les anciennes se chargent, même clé de profil, d'échelle et de géométrie), le **dessin** de chaque objet : les pixels de la région d'icône qui diffèrent du fond uni connu du menu (`IconGeometry.empty_colors`), hors zones neutralisées, avec leurs couleurs exactes (zlib puis base64).

- **Apprentissage** : `read_screen` expose (`ScreenRead.drawings`) le dessin de chaque case d'un menu dont l'objet est identifié valablement (gabarit, empreinte apprise ; l'apprentissage par survol y conduit à la lecture suivante), curseur vide, cadre vérifié, lecture cohérente. `ScreenObserver` l'enregistre (écriture atomique, seulement si un dessin est nouveau ; un échec d'écriture n'affecte pas la lecture). Un reflet d'enchantement n'est jamais identifié dans un menu, donc jamais appris. Le chemin des menus (gabarits et empreintes) est inchangé.
- **Seuils** : un dessin n'est utilisé que s'il couvre au moins `DRAWING_MIN_FRACTION` (25 %) des pixels conservés de l'icône et compte au moins `DRAWING_MIN_COLORS` (3) couleurs ; une case de fond seul n'est jamais un objet.
- **Identification** (`identify_drawing`, barre seulement) : tous les pixels d'objet d'un dessin appris doivent être égaux ; **exactement un objet** doit correspondre, sinon `unreadable` avec motif (dessin jamais appris, plusieurs objets, collision). Un même objet garde jusqu'à `DRAWINGS_PER_ITEM` (4) dessins distincts (chacun se compare exactement) ; les suivants sont refusés.
- **Collisions** : un même dessin pour deux objets est inutilisable pour toujours ; il en va de même de deux dessins d'objets différents dont les pixels d'un dessin sont inclus, à couleurs égales, dans ceux de l'autre (ils se confondraient). Un dessin en collision qui correspond rend la case illisible.
- **Limite** : un objet jamais appris dans un menu n'est pas couvert ; un autre objet jamais vu dont le rendu contiendrait exactement tous les pixels d'un dessin appris serait pris pour lui (le seuil de 25 % et de 3 couleurs rend ce cas improbable pour un bloc rendu, non exclu). Les objets plats ne sont pas identifiés par gabarit en vue de jeu. **À qualifier en jeu.**

## 7. Plan de tests

Toutes les trames sont **générées par du code** (`tests/screen_fixtures.py`, sans fichier binaire) avec une **police et un thème fictifs** : aucun actif Minecraft n'entre dans le dépôt. Coordonnées et noms de monde fictifs. Chaque cas suit le style `unittest` existant (`test_forge_observation.py`).

| Fixture (nom) | Contenu | But |
| --- | --- | --- |
| `f3_nominal_s2`, `f3_nominal_s3_1080p`, `f3_nominal_s1_small` | F3 fictif aux échelles 1, 2, 3 et résolutions 854×480, 1280×720, 1920×1080 | Échelle et régions calculées, lecture nominale. |
| `f3_negative_sign`, `f3_ambiguous_glyph` | Coordonnée négative ; un glyphe altéré | Signe lu ; ligne `UNREADABLE`, aucune devinette. |
| `f3_reduced_debug` | Lignes position et bloc visé absentes | `MASKED` ; capacités retirées avec motif ; moteur sans action. |
| `f3_closed` | Aucune surcouche F3 | `MASKED` position ; demande de réouverture. |
| `f3_partially_covered` | Rectangle d'une autre fenêtre sur la ligne `XYZ` | Zone recouverte ⇒ `UNREADABLE` (observation masquée). |
| `f3_block_mismatch`, `f3_facing_mismatch` | `Block` ≠ floor(`XYZ`) ; `Facing` contraire au lacet | `INCONSISTENT`. |
| `f3_version_variants` | Deux dispositions de lignes fictives | Profil de format par version ; version inconnue ⇒ pas de lecture. |
| `seq_dimension_switch`, `seq_teleport_jump`, `seq_stationary_burst` | Suites de trames | Époque et `session_id` ; saut impossible ⇒ `INCONSISTENT` ; `stationary` dérivé. |
| `hud_hand_empty`, `hud_hand_item`, `hud_offhand_item` | Barre rapide fictive | `empty_hands`. |
| `chest_27_s2`, `chest_54_s3` | Coffre simple et double, cases remplies | Géométrie, `menu_slot_centers`, comptes. |
| `chest_slot_unreadable` | Une case recouverte par une infobulle | `chest_slots = None` (jamais une case vide). |
| `chest_title_unknown` | Géométrie de coffre, titre inattendu | `Interface.UNKNOWN`, refus (menu de plugin). |
| `chest_cursor_holding` | Pile flottant au curseur | `cursor_empty = False`. |
| `furnace_progress_0_50_100`, `crafting_3x3`, `inventory_2x2`, `bed_screen` | Autres interfaces | E8, détection de type, progression. |
| `pause_menu`, `death_screen`, `chat_open` | Écrans avec curseur visible | Jamais pris pour un inventaire : garde du clic. |
| `window_frozen_frame`, `window_black`, `window_moved`, `window_minimized` | Trame identique, noire, rectangle changé, fenêtre réduite | `STALE` / `Uncertain` ; arrêt de la lecture. |
| `phase_counter_*` | Suites réveil / pause / perte de focus / désaccord visuel | Compteur, décroissance de confiance, refus de dormir sans concordance. |
| `options_default.txt`, `options_azerty_remap.txt`, `options_attack_unbound.txt`, `options_scale3_unicode.txt`, `options_lang_fr.txt`, `options_packs.txt`, `options_duplicate_keys.txt`, `options_missing`, `options_truncated.txt` | Fichiers d'options fictifs, écrits dans un dossier temporaire | Profil, raccourcis, échelle effective ; fichier absent ou mal formé ⇒ `UNKNOWN`. |

Tests de comportement (avec `FakeDesktop` à entrées simulées) :

- **Observation périmée** : horloge simulée ; âge ≥ seuil ⇒ aucune entrée ; trame antérieure à la barrière écartée.
- **Interface fermée entre l'observation et le clic** : curseur `showing` passe à `False` avant l'appui ⇒ aucun appui émis. S'il passe à `False` **après** l'appui ⇒ bouton relâché, résultat `uncertain`, moteur suspendu.
- **Clic sur un faux écran** : écran de mort ou de pause avec curseur ⇒ refus.
- **Trame confirmée trop ancienne** (> seuil de clic) ⇒ refus ; vignette de case modifiée ⇒ refus.
- **Échec avant relâchement** : `SendInput` échoue après l'appui ⇒ relâchement tenté (circuit existant) et `uncertain`.
- **Observation distincte** : pas de nouvelle trame ⇒ `Aucune observation distincte` ; effet absent sur écran gelé ⇒ `uncertain`.
- **Latence** : effet visible après le délai maximal ⇒ `uncertain`, puis `reconcile` à un tick distinct.
- **Mémoire** : instantanés avec et sans `metadata.provenance` (anciennes bases lisibles, même tick à charge identique, confiances finies).
- **Catalogue** : table qualité → capacités retirées et motifs ; `context.observation` ; réinstallation après réouverture de F3.
- **Adaptateur** : case illisible ⇒ `chest_slots=None` ; curseur inconnu ⇒ `False` ; `metadata` conforme à `same_evidence`.
- **Moteur de bout en bout** : `tests/test_engine_screen.py` sur le modèle de `test_engine_forge.py` avec une `FrameSource` scriptée.
- **Arrêt** : arrêt demandé pendant la lecture ⇒ `Stopped`, aucune entrée.

Niveau de preuve visé pour ces tests : **simulation**. Aucun résultat Minecraft n'en découle (exemple : format réel de F3).

## 8. Questions ouvertes et découpage en lots

### 8.1 Décisions du joueur (2026-12-11)

| Question | Décision |
| --- | --- |
| Q1. Stratégie de lecture | **A + numpy (B1)** : gabarits de police bitmap, structure des menus, empreintes d'icônes ; numpy pour accélérer. Pillow non retenu, autres options B écartées pour l'instant ; protocoles interchangeables. numpy épinglé dans `requirements.txt` au premier lot qui l'utilise, non installé maintenant. |
| Q2. Ressources du client | Lecture **en lecture seule** (police, fichier de langue, packs actifs) autorisée pour construire des gabarits locaux, jamais versionnés ; rien n'est écrit dans l'instance. |
| Q3. F3 | L'outil peut l'ouvrir : une seule touche (raccourci lu dans `options.txt`), seulement si la capture montre F3 fermé, puis vérification par une observation distincte ; même circuit de validation. |
| Q4. Phase jour/nuit | Déduction visuelle prudente **combinée** à une estimation par compteur (section 1.6). Dormir exige la concordance ; sinon phase inconnue, pas de tentative. Phase inconnue autorisée pour les actions qui n'en dépendent pas : assouplissement de `check_state` dans un lot dédié (L9). |
| Q5. `options.txt` illisible | Aucune entrée de jeu ; motif `unknown_keys` transmis à la manageuse ; observation seule. |
| Q6. `reducedDebugInfo` | Observation seule, aucune action ; pas de saisie de position par l'opérateur. |
| Q7. Seuils | Acceptés comme valeurs de départ, à qualifier en jeu : capture ≤ 250 ms avant l'appui, 2 trames concordantes, rafale de 2 trames pour l'immobilité, curseur système vérifié juste avant l'appui, maintien ≤ 80 ms, relâchement garanti. |
| Q8. Touche numérique | **Refusé** : pas de transfert par touche numérique. |
| Q9. Ajouts additifs | Acceptés sans migration : `context.observation` (JSON/MCP v1) et `metadata.provenance` (mémoire), sous réserve de tests de compatibilité (anciens clients, bases existantes) dans le lot qui les introduit. `memory.py` vérifié : additif (section 2.3). |
| Q10. Menus de plugin | Refus par défaut ; **liste blanche configurable de titres** (clé facultative, additive) ; un titre listé n'est accepté que si la géométrie est celle d'un conteneur standard reconnu. |

### 8.2 Interfaces figées par le lot 0 (livré, simulation)

1. `FrameLike`, `WindowIdentity`, `CursorState`, `CapturedFrame`, `FrameSource` (frontière runtime/src).
2. `Source`, `Quality`, `Field`, `ScreenObservation`, `to_engine()` et les clés `metadata`.
3. `ClientProfile` et la sortie du parseur d'options.
4. `GlyphReader`, `IconReader`, modèle de régions (`LayoutModel`). Aucune dépendance n'y est requise ; `numpy` n'entre qu'avec le premier lot qui l'utilise (L3).
5. Générateur de trames fictives (`tests/screen_fixtures.py`), pour que tous les lots testent contre les mêmes données.

Niveau de preuve : simulation (`tests/test_screen_contracts.py`). Les écarts du code par rapport aux esquisses de la section 1 sont consignés en 1.7 et dans les blocs de la section 1.3.

**Fixtures déjà fournies** : `f3_*` (nominal aux échelles 1, 2 et 3, signe négatif, glyphe ambigu, `reduced_debug`, `closed`, `partially_covered`, `block_mismatch`, `facing_mismatch`, `f3_layout_b` pour `f3_version_variants`), `chest_27_s2`, `chest_54_s3`, `chest_slot_unreadable`, `chest_title_unknown`, `chest_cursor_holding`, `hud_frame` (cas `hud_hand_*` par paramètres), `pause_menu`, `window_black`, `frozen_pair`, `moved_window_pair`, `window(minimized=True)`, `FakeClock`, `ScriptedFrameSource`.

**Fixtures non encore couvertes** (section 7) et lot qui les ajoute :

| Fixture | Lot |
| --- | --- |
| `furnace_progress_0_50_100`, `crafting_3x3`, `inventory_2x2`, `bed_screen` | L4 (géométrie des interfaces) ; four et établi servent aussi E8 |
| `death_screen`, `chat_open` | L4 (reconnaissance d'interface), vérifiées par L6 (garde du clic) |
| `seq_dimension_switch`, `seq_teleport_jump`, `seq_stationary_burst` | L7 (assemblage et continuité entre observations) |
| `phase_counter_*` | L9 |
| `options_*.txt` (dont `options_missing` et `options_truncated.txt`) | L2 |

### 8.3 Lots parallélisables ensuite

| Lot | Contenu | Fichiers (nouveaux) | Dépend de |
| --- | --- | --- | --- |
| L1 | Source de trames Win32 : identité, DPI, curseur, barrière, arrêt ; implémente `FrameSource` | `runtime/screen_source.py`, tests avec fenêtre Tkinter | lot 0 (`screen_contracts.py`) |
| L2 | Parseur d'options (produit `OptionsReading`), échelle effective, table touches → codes, calcul de `ClientProfile` | ajouts à `screen_profile.py` ou nouveau `src/minecraftia/client_profile.py` qui réexporte ses types (+ lecture disque `runtime/client_files.py`) | lot 0 (`screen_profile.py`) |
| L3 | Gabarits de glyphes (implémente `GlyphReader` ; premier usage de numpy : épinglage dans `requirements.txt`, version qualifiée sur Python 3.12, après accord d'installation), parseur et recoupements F3, ouverture de F3 par une touche | `screen_text.py`, `screen_f3.py` | lot 0 (`screen_reading.py`, fixtures) ; L2 pour la touche F3 |
| L4 | Géométrie des interfaces, cases, curseur, quantités (implémente `LayoutModel` ; respecte les règles de 1.7 : indices contigus, pile non annotée = 1) ; fixtures restantes de 8.2 | `screen_layout.py`, `screen_menus.py` | L3 (protocole) |
| L5 | Identification d'icônes par empreintes (A3) ; implémente `IconReader` | `screen_icons.py` | L3 |
| L6 | Politique : masque de capacités, motifs (`ProfileReason` et `reduced_debug_info`…), garde du clic, liste blanche de titres | `screen_policy.py` | lot 0 (`screen_observation.py`, `screen_profile.py`) |
| L7 | Assemblage : lecteur, adaptateur, `ScreenObserver`, test moteur de bout en bout | `screen_reader.py`, `screen_adapter.py`, `runtime/screen_observer.py` | L1–L4, L6 |
| L8 | Intégration (hors lots parallèles) : `scripts/mc.py`, `manager.context` (`observation`), `metadata.provenance` avec tests de compatibilité, README, `docs/control-windows.md`, état | fichiers existants | L7, **après** les agents qui modifient aujourd'hui `engine.py`, la configuration, README et `control-windows.md` |
| L9 | Phase et compteur jour/nuit (section 1.6) **et** assouplissement de `check_state` (phase inconnue autorisée pour les actions qui n'en dépendent pas) ; modifie `engine.py`/`navigation.py` : séquentiel, après les agents qui y travaillent, tests de non-régression | `screen_phase.py` ; `engine.py`, `navigation.py` | L7 (lecture), qualification du ciel |

Modules du lot 0 : `screen_contracts.py` (`FrameLike`, `Rect`, `region`, `frame_ok`, `WindowIdentity`, `CursorState`, `CapturedFrame`, `FrameSource`), `screen_observation.py` (`Source`, `Quality`, `Field`, `Problem`, `Interface`, `SlotReading`, `MenuReading`, `WorldReading`, `ScreenObservation`, `ScreenUncertain`, `METADATA_KEYS`, `jsonable`), `screen_profile.py` (`ClientProfile`, `OptionsReading`, `ProfileReason`), `screen_reading.py` (`GlyphReader`, `IconReader`, `LayoutModel`, `FixedLayout`), fixtures dans `tests/screen_fixtures.py`. La section 2 présente l'architecture cible ; les noms de fichiers de ses schémas (`client_profile`, `screen_text`, etc.) sont ceux des lots à venir.

Hors périmètre de ce document : `ScreenControl` (E6) et les actions `fabrication`/`four` (E8). Ils consomment les interfaces ci-dessus (`menu_slot_centers`, `click_permission`) et se planifient après L7.

## 9. Vérification contre AGENTS.md

- **Aucun mod, plugin, datapack, commande ni droit d'opérateur** : seules la capture d'écran, la lecture en lecture seule d'`options.txt` et des ressources du client, et les entrées Windows sont utilisées. `forge/` reste hors du chemin.
- **Rien de codé en dur** : échelle, résolution, pack, langue, version, raccourcis et disposition sont détectés ou configurés (section 3). Les formats de F3 sont des profils par version, à qualifier.
- **Réglages du client intacts** : `options.txt` n'est jamais écrit, F3+H est exclu (il modifie un réglage) ; l'ouverture de F3 est une bascule d'affichage par la touche du joueur, pas un réglage, aucune modification demandée au joueur.
- **Serveur** : `reducedDebugInfo`, latence, autres joueurs et menus de plugin traités (section 4), avec information de la manageuse.
- **Invariants d'une action** : observation récente liée à la fenêtre, une action bornée, arrêt à chaque étape, observation distincte après action, suspension si ambigu (sections 2.4 et 5).
- **Nouvelle dépendance** : seule `numpy` est retenue (Q1), non installée, à épingler et qualifier dans son premier lot ; les autres options B sont écartées.
- **Dépôt** : aucune capture réelle ni actif Minecraft ; fixtures générées avec une police fictive.

#### Mesure en jeu après optimisation (2026-12-13, sur `8c103b9`)

Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde de qualification restauré, fenêtre 2752 × 1104, F3 ouvert, échelle 4. Durée d’une requête `state` par `mc.py json --screen` (aller-retour complet, client local), six requêtes par processus :

| Scène | Configuration | Première | Suivantes | Avant (10.19) |
| --- | --- | --- | --- | --- |
| Vue de jeu | qualification | 1,00 s | 0,13 à 0,17 s | 1,6 s puis ≈ 0,75 s |
| Vue de jeu | + `client_jar` (gabarits) | 0,91 s | 0,13 à 0,15 s | 1,9 s puis ≈ 0,79 s |

Profil d’une `observe` (lecture seule) : `observe_report` 176 ms, dont la capture Windows 67 ms pour deux images (≈ 34 ms chacune, `win_capture.grab`) et `read_screen` 105 ms ; construction de l’observateur 350 ms, une fois par processus. Coffre ouvert (essai autorisé, même processus `json --screen` qui ouvre et ferme le coffre, gabarits actifs) : `state` 0,16 à 0,18 s ; `execute open` confirmé en 0,75 s et `execute close` en 0,56 s, aller-retour complet avec preuves. Un nouveau processus lit un coffre déjà ouvert avec `reading.empty_hands` nul (mains inconnues sous un menu, jamais devinées vides) et `open_chest` nul ; seul `close` est offert (voir la section 10.21 de [execution-ecran.md](execution-ecran.md)). La marge face aux 1,5 s du moteur passe d’environ deux lectures à une dizaine.

