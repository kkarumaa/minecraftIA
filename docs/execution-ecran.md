# Backend d'exécution par écran (`ScreenControl`, E6) — interface validée

**Statut : proposition, en attente de validation du joueur.** Aucun code n'est écrit. Ce document prépare l'exigence E6 ([état](pilotage/etat.md)) sur le modèle de [observation-ecran.md](observation-ecran.md), dont il réutilise les contrats (`ScreenObservation`, `ClientProfile`, `click_permission`, `CapturedFrame`). Date : 2026-12-12, base `be9bad0`.

Principe directeur : **entrées Windows seules, aucun mod, aucune commande, aucun réglage du client modifié** ([AGENTS.md](../AGENTS.md#indépendance-vis-à-vis-du-client-et-du-serveur)). Une action n'est émise que sur une observation récente et cohérente ; son effet n'est cru que sur une observation distincte. **Une entrée dont le contexte est inconnu n'est jamais émise** (Q5, Q6).

Légende : **[mesuré]** résultat obtenu sur les essais en direct (observation-ecran.md 1.13–1.20) ; **[estimé]** déduit du code ou d'une mesure voisine ; **[à qualifier]** connaissance générale de Minecraft 1.20.x non vérifiée dans ce dépôt, à confirmer sur l'instance vanilla 1.20.6 avant d'être codée.

## 1. Périmètre, non-objectifs, invariants

### 1.1 Périmètre

`ScreenControl` est le backend d'**exécution** de la chaîne écran : il implémente `execute`/`validate` du contrat `Engine` en face de `ScreenObserver` (qui lit déjà), sur Windows et Minecraft Java 1.20.x, solo ou serveur. Premier lot : les actions de la section 3, chacune qualifiée une à une sur l'instance vanilla FTB et le monde `MinecraftIA-Qualification` restauré ([monde-qualification.md](monde-qualification.md)).

### 1.2 Non-objectifs (E6)

- **Fabrication, four, sommeil** (E8) : le sommeil attend aussi la qualification du ciel (dette L9). Aucune action sur le lit.
- **Aucun clic gauche dans le monde** (`world_click_allowed = False`, [screen_policy.py:88](../src/minecraftia/screen_policy.py)) : pas de casse, pas d'attaque.
- **Aucun transfert par touche numérique** (Q8). Aucune saisie clavier de texte, aucune commande de chat.
- **Aucune navigation à l'estime** : `walk` et `navigate` restent hors du premier lot (voir 3.0) ; le lot ne déplace pas le joueur.
- Pas de nouvelle dépendance, pas de pilote noyau ni HID virtuel ([control-windows.md](control-windows.md#comparaison-des-méthodes-dentrée)), pas de modification du protocole v1 hors ajouts additifs (section 5).
- Ne remplace ni ne supprime le chemin Forge (`runtime/forge_control.py`) ni le mode assisté (`mc.py session`).

### 1.3 Invariants d'AGENTS.md et leur traduction

| Invariant | Traduction dans `ScreenControl` |
| --- | --- |
| 1. Observation récente, bonne fenêtre/session/contexte, préconditions (position, vue, cible) | `Engine.propose` (âge ≤ `MAX_AGE`, `same_evidence`, `plan_observed`, `check_state`) **puis** confirmation légère juste avant l'entrée (6.2). Fenêtre : `WindowIdentity.same_window`, premier plan, non réduite. |
| 2. Une seule action bornée ; focus, délai, arrêt ; relâcher toutes les entrées, même après échec partiel | Un `InputPlan` (4.2) d'au plus 5 s (`MAX_SECONDS`, [minecraft_control.py:23](../runtime/minecraft_control.py)). `guard` avant chaque étape ; propriété des entrées dans un tableau partagé ; relâchement dans un `finally` **et** par un moniteur indépendant. |
| 3. Observation distincte qui prouve l'effet | Barrière `not_before = fin de l'entrée + stabilisation` sur `FrameSource.grab` ([screen_source.py:144](../runtime/screen_source.py)) ; `Engine.confirm` exige `tick` strictement supérieur ([engine.py:288](../src/minecraftia/engine.py)). Le compte d'événements `SendInput` n'est qu'une preuve d'insertion. |
| 4. État illisible, périmé, incohérent ou effet ambigu : suspendre, réobserver ; reprise sans doublon | `transact` marque `uncertain` et `Engine.pending` bloque toute autre action ([engine.py:296-343](../src/minecraftia/engine.py)). `reconcile` relit sans rien envoyer. Pour chaque action, 3.x décrit l'effet possible de l'entrée partielle. |
| Arrêt d'urgence, focus | F8 ou fichier d'arrêt via `Windows.check_stop` ([minecraft_control.py:218](../runtime/minecraft_control.py)) vérifié avant chaque étape (borne ≤ 100 ms) ; perte de focus ou fenêtre modifiée ⇒ abandon et relâchement. |

## 2. Architecture

### 2.1 Séparation logique pure / plateforme

```
src/minecraftia/ (pur, testable sans fenêtre)            runtime/ (Windows)
┌─────────────────────────────────────────────┐          ┌────────────────────────────────────────┐
│ screen_input.py    InputStep, InputPlan,    │  plan    │ screen_control.py  ScreenControl       │
│   plan_* (touches du profil -> étapes),     │ ───────► │   (backend de Engine : observe/guard   │
│   bornes, analyse des entrées tenues        │          │    déléguées au ScreenObserver,        │
│ screen_actions.py  fiches d'actions (3.x) : │          │    execute, validate, maintain)        │
│   préconditions, effets attendus, verify_*  │ ◄─────── │ ScreenInputs  adaptateur de            │
│ screen_click.py    ClickSequencer (garde du│  trames, │   minecraft_control.Windows : touche   │
│   clic, machine à états, trames injectées)  │  curseur │   par scancode, bouton, mouvement      │
│ screen_aim.py      calibration du regard    │          │   relatif, SetCursorPos, GetCursorInfo │
└─────────────────────────────────────────────┘          └────────────────────────────────────────┘
```

Règles ([observation-ecran.md 2.1](observation-ecran.md)) : `src/` n'importe jamais `runtime/` ; `runtime/` ne contient aucune règle de décision. Les modules `screen_*` existants (`screen_policy`, `screen_menus`, `screen_reader`) ne sont pas modifiés, sauf ajout de fonctions pures (voir 2.3).

### 2.2 Réutilisation de l'existant

| Brique | Réutilisée telle quelle | Adaptation (additive) |
| --- | --- | --- |
| `Windows` (`guard`, `guard_window`, `check_stop`, `focus`, `point`, `release`, `lock`, `client_box`) [minecraft_control.py:91-358](../runtime/minecraft_control.py) | oui | `key`/`preflight` ne connaissent que la table `KEYS` fixe (lignes 25-38, 74, 247) : ajouter `key_code(code, pressed)` par scancode (+ drapeau étendu) sans toucher à `KEYS` ni à `perform` existants. `ScreenInputs` l'enveloppe, comme `Inputs` dans [forge_control.py:100-112](../runtime/forge_control.py). |
| Moniteur de relâchement (`watchdog`, `run_action`, lignes 403-454) | principe | Un processus par action coûte un démarrage `spawn` Python **[estimé]** de l'ordre de 0,1–0,3 s ; voir N9 (moniteur par session). |
| `click_permission`, `ScreenPolicy.strict`, `ClickConfirmation`, `ClickTarget` ([screen_policy.py:82-494](../src/minecraftia/screen_policy.py)) ; `hovered_confirmation`, `parked_confirmation`, `click_target_with_parked` ([screen_reader.py:858-872](../src/minecraftia/screen_reader.py)) | oui, sans changement | Le `ClickSequencer` ne fait que produire la séquence de trames que la garde exige. |
| Point de stationnement (`PARK_OFFSET`, [screen_layout.py:34](../src/minecraftia/screen_layout.py) ; `ScreenRead.parking_point`) et crochet `parker` ([screen_adapter.py:120-122](../src/minecraftia/screen_adapter.py)) | oui | `ScreenControl.park()` fournit le `parker` : le curseur n'est jamais déplacé hors du circuit d'entrées. |
| `Observation.metadata["menu_slot_centers"]`, `Action.point` | oui | Pas de nouvelle clé. |
| `transfer_slot` ([forge_control.py:22](../runtime/forge_control.py)) | logique de choix de case | Extraite en fonction pure de `screen_actions.py` (ordre des cases du coffre, hotbar en dernier) ; le chemin Forge garde sa copie, non modifiée. |

### 2.3 Insertion dans `Engine.propose` sans casser le chemin actuel

`Engine` accepte un seul `backend` ([engine.py:233](../src/minecraftia/engine.py)). `ScreenControl(observer, inputs, policy)` **compose** `ScreenObserver` : `observe`, `guard`, `capabilities` (dynamique), `capability_limits`, `context` sont délégués ; il ajoute `execute(action, before)` et `validate(action, before)` (déjà prévus : `Engine.propose` appelle `validate` puis `execute`, lignes 310-333). `ScreenObserver.execute` continue de refuser ([screen_adapter.py:104](../src/minecraftia/screen_adapter.py)) : `mc.py observe` et tous les chemins de lecture seule restent identiques. La construction se fait par une nouvelle fabrique `build_screen_control` à côté de `build_screen_observer`. `capabilities` = capacités du masque d'observation **∩** actions qualifiées par `ScreenControl` (table de qualification, 7.4) : une action non qualifiée n'est pas offerte, et `qualification` passe de `screen_unqualified` à `screen_operator_trial` tant qu'un opérateur est requis.

Deux catégories d'actions, **distinctes** (point central, voir N1) :

- **A. Actions du catalogue** (déjà dans `RULES`, [engine.py:23-36](../src/minecraftia/engine.py)) : `look`, `open`, `close`, `transfer_exact`. Elles passent par `propose` (observation `engine.Observation`, `plan_observed`, `verify_observed`). Aucun changement du moteur n'est nécessaire pour leur plan ; `ScreenControl.execute` traduit l'`Action` (touches/boutons/`delta`/`point`) en `InputPlan`.
- **B. Actions d'entretien de session** (`maintain`) : sortie de pause, ouverture de F3, stationnement. Elles s'exécutent **avant** qu'une `engine.Observation` soit acceptable : en pause ou F3 fermé, `to_engine` refuse (`unsupported_interface`, `f3_closed`), donc `propose` est inapplicable. Elles partent de la `ScreenObservation` de `observe_report()` et suivent les mêmes invariants (une action, trame distincte, arrêt, relâchement), avec leur propre vérification pure (`verify_*`). Elles ne figurent pas dans le catalogue de la manageuse ; chaque appel est journalisé comme `maintenance` avec son résultat.

### 2.4 Contrat de `ScreenControl` (esquisse)

```python
class ScreenControl:                                   # runtime/screen_control.py
    qualification = "screen_operator_trial"
    capabilities: tuple                                # propriété dynamique : masque ∩ qualifiées
    def observe(self) -> Observation                   # délégué à ScreenObserver
    def guard(self) -> None                            # délégué (arrêt + identité + premier plan)
    def validate(self, action, before) -> None         # bornes du plan, liaisons de touches connues, garde du clic
    def execute(self, action, before) -> None          # plan -> entrées -> relâchement ; lève Uncertain/ControlError
    def maintain(self, report) -> MaintenanceResult    # catégorie B ; "none" si rien à faire
    def park(self, point) -> None                      # parker de ScreenAdapter, même circuit d'entrées

# src/minecraftia/screen_input.py (pur)
@dataclass(frozen=True)
class InputStep:  kind: Literal["key_down","key_up","button_down","button_up","move_rel","move_to","wait"]; ...
@dataclass(frozen=True)
class InputPlan:  steps: tuple[InputStep, ...]; max_seconds: float; holds: frozenset   # clés/boutons acquis
def plan_keytap(profile, binding, hold=0.05) -> InputPlan     # refuse si la liaison est inconnue
def plan_pulse_look(dx, dy) -> InputPlan
def plan_click(button, point, hold=0.08) -> InputPlan         # n'existe que sous garde (ClickSequencer)
```

Les noms sont indicatifs (proposition, à figer au lot 0). Les plans sont des données : testables par comparaison avec les étapes attendues, sans fenêtre.

## 3. Actions du premier lot

Notation par action : **P** paramètres ; **Pré** préconditions observables ; **E** entrées émises ; **B** bornes ; **Eff** effet attendu ; **Preuve** observation qui le prouve ; **Réc** réconciliation si ambigu. Pour toute action, F8/fichier d'arrêt, perte de focus et fenêtre modifiée interrompent l'exécution avec relâchement, et le résultat est alors `uncertain` si au moins une entrée a été émise.

### 3.0 Vue d'ensemble et ordre de qualification proposé

| Ordre | Action | Catégorie | Dépend de | Entrées | Risque monde |
| --- | --- | --- | --- | --- | --- |
| 1 | Sortie de l'écran de pause | B | profil (touche d'échappement fixe) | 1 touche | nul |
| 2 | Ouverture/fermeture de F3 | B | profil (touche F3, Q3) | 1 touche | nul |
| 3 | Stationnement du pointeur | B | interface de menu | 0 touche, 1 déplacement absolu | nul |
| 4 | Regard (`look`, recalage F3) | A | 1, 2, sensibilité, entrée brute | mouvement relatif | faible (caméra) |
| 5 | Fermeture d'une interface (`close`) | A | 3 (curseur vide) | 1 touche | faible (pile lâchée si curseur plein : exclu) |
| 6 | Ouverture d'un coffre visé (`open`) | A | 2, 4 | 1 clic droit (liaison « use ») | moyen (clic dans le monde) |
| 7 | Prise puis pose d'une pile | A (primitives) | 3, 5, 6, garde du clic | 1 clic gauche par action | moyen (clic en menu) |
| 8 | Transfert simple (`transfer_exact`) | A | 7 | Maj + clic gauche | moyen |

`walk`/`navigate` (déplacement) restent hors lot : ils exigent la qualification du pas, de la zone et de l'entrée de touche en monde, et ne sont pas nécessaires aux actions ci-dessus. Question N7.

### 3.1 Sortie de l'écran de pause (B)

Contexte [mesuré] : avec `pauseOnLostFocus:true`, le jeu en solo ouvre l'écran de pause dès qu'il perd le premier plan, et seul Échap le lève (1.13).

- **P** : aucun. **Pré** : `interface = PAUSE` lue sur ≥ 2 trames concordantes, fenêtre au premier plan et non réduite (`Windows.focus` si besoin, qui n'envoie aucune touche), profil sans motif bloquant. Refusée si l'écran de pause n'est pas l'écran de pause du jeu (menu de titre, de mort, chat : autres interfaces, jamais traitées).
- **E** : appui et relâchement de la touche physique Échap (scancode 0x01, touche fixe de GLFW **[à qualifier]**, ce n'est pas un raccourci de `options.txt`). **B** : appui ≤ 80 ms, 1 seule tentative.
- **Eff / Preuve** : trame distincte postérieure à la barrière montrant la vue de jeu (`Interface.WORLD`) ; la souris est de nouveau capturée (`CursorState.showing = False` **[à qualifier]**). Aucune lecture du monde n'est utile avant d'avoir rouvert F3 si nécessaire.
- **Réc** : si la trame suivante montre encore la pause, **ne pas renvoyer** : une deuxième pression sur Échap pourrait rouvrir la pause après sa sortie tardive (latence). Attendre une trame au-delà de la latence mesurée, puis relire ; deux lectures divergentes ⇒ suspension.
- **Cas serveur** : sur un serveur en ligne la pause ne gèle pas le monde et `pauseOnLostFocus` n'ouvre pas toujours l'écran **[à qualifier]** ; l'action ne s'applique que si l'écran de pause est lu.

### 3.2 Ouverture/fermeture de F3 (B)

Décision Q3 : ouverture par l'outil, une touche, seulement si F3 est fermé de façon certaine, avec vérification par observation distincte. La décision et la vérification existent en pur ([screen_f3.py:696-765](../src/minecraftia/screen_f3.py) : `decide_f3_open`, `verify_f3_opened`).

- **Pré** : vue de jeu (WORLD), F3 `CLOSED` certain, profil sans `unknown_keys`/`unreadable_scale`, `reducedDebugInfo` inactif, trame ≤ `MAX_AGE`, aucun menu. **E** : appui/relâchement de la touche F3 (`F3_KEY`, surchargeable par configuration ; [screen_f3.py:42](../src/minecraftia/screen_f3.py)). **B** : appui ≤ 80 ms.
- **Preuve** : `verify_f3_opened` sur une trame postérieure (`CONFIRMED` si F3 `OPEN`).
- **Fermeture** : symétrique, déclenchée seulement par la configuration de session (F3 reste ouvert par défaut : les lectures en dépendent). Hors du premier lot sauf demande contraire (N6).
- **Réc** : une touche F3 est une **bascule**. Si l'état est inconnu après la touche, ne pas retoucher ; relire. Le risque d'inversion (deux appuis qui referment) justifie la règle « une tentative, puis réobservation ».

### 3.3 Stationnement du pointeur (B)

- **Rôle** : lire les cases d'un coffre exige le curseur système hors des cases ([observation-ecran.md 1.10](observation-ecran.md), `needs_parking`, `parking_point`).
- **Pré** : interface de menu reconnue (coffre standard accepté par `menu_acceptance`), point de stationnement calculé dans la fenêtre. **E** : `Windows.point` (`SetCursorPos` en coordonnées client, [minecraft_control.py:280-295](../runtime/minecraft_control.py)), aucune touche ni bouton. **B** : un seul déplacement ; le point est celui de `ScreenRead.parking_point` (bandeau du titre, décision du joueur 1.20).
- **Preuve** : trame distincte, `cursor_not_parked` absent, curseur système lu dans le client hors de toute case (`CursorState.client_xy`).
- **Réc** : aucun effet sur le monde ; en cas d'échec, relire. Si une **pile est portée**, le stationnement la pose au point de stationnement sans clic (elle reste attachée au pointeur) : jamais de clic implicite.
- **Garde** : pas d'`auto_park` pendant un clic (voir [screen_adapter.py:12-17](../src/minecraftia/screen_adapter.py)).

### 3.4 Regard : lacet et tangage (A, `look`)

La capacité `look` existe (`dx`, `dy` entiers dans ±12, vérifiée par F3 : [engine.py:25](../src/minecraftia/engine.py), `verify_motion` [navigation.py:100-104](../src/minecraftia/navigation.py)). Le premier lot qualifie son exécution et ajoute une **calibration**, pas un nouveau nom de capacité.

- **P** : `dx`, `dy` (unités : counts de souris, ±12). **Pré** : vue de jeu, F3 ouvert et lisible (lacet/tangage à 0,1°, [mesuré] format 1.20.6 `screen_f3.py:88`), joueur immobile, pas de menu, hors butée (|pitch| < 89°), `rawMouseInput`/sensibilité connus (section 4).
- **E** : une impulsion `SendInput` `MOUSEEVENTF_MOVE` relative découpée par `motion_steps` ([minecraft_control.py:82-88](../runtime/minecraft_control.py)), 10 ms par pas, ≤ 120 ms au total. **B** : |dx|,|dy| ≤ 12 par action (≈ 1,8° par axe à sensibilité 0,5 **[estimé]**, voir ci-dessous).
- **Eff / Preuve** : variation de lacet/tangage dans le sens demandé, `ANGLE_ERROR = 0,2°` hors du signe (navigation.py:100-104), position inchangée à `POSITION_ERROR`.
- **Recalage F3** : le gain (degrés par count) est **estimé** par la formule de la sensibilité du client **[à qualifier]** : `deg_par_count = (0,6·s + 0,2)³ · 8 · 0,15` avec `s = mouseSensitivity` ([`_to_sensitivity`](../src/minecraftia/screen_profile.py), normalisé 0–1). Il n'est jamais cru : après chaque `look`, le gain **mesuré** (variation F3 / counts) remplace l'estimation dans `AimCalibration`, avec moyenne glissante bornée et rejet des valeurs aberrantes. Un objectif en degrés se décompose en plusieurs `look` successifs, **chacun vérifié** par une trame distincte (jamais une rafale non vérifiée).
- **Entrée brute** : voir 4.3. Si `rawMouseInput = true` et que `SendInput` relatif n'est pas pris en compte, la rotation observée est nulle : refus `effect_unverified`, jamais de répétition automatique. La première qualification mesure ce point [control-windows.md, diagnostic 3-4](control-windows.md#diagnostic-différentiel).
- **Réc** : une rotation nulle ou excessive (> 35°) rend l'action `uncertain` ; reprendre une observation avant toute autre commande. Après un `look`, ne pas supposer le regard : relire F3.

### 3.5 Ouverture d'un coffre visé (A, `open`)

- **Pré** ([engine.py:152-157](../src/minecraftia/engine.py), [interactions.py:236-242](../src/minecraftia/interactions.py)) : vue de jeu, jour confirmé si la session l’exige (`require_day`, défaut vrai), mains vides (barre lue), bloc visé de type `chest` (F3) dans `config.chests`, à portée < 4,5, partenaire du double coffre autorisé, F3 ouvert, `reducedDebugInfo` inactif.
- **E** : la liaison « utiliser » lue dans `options.txt` (`key.use`, par défaut bouton droit) : appui ≤ 80 ms puis relâchement. Si la liaison est un bouton de souris : `MOUSEEVENTF_RIGHTDOWN/UP` ; si c'est une touche : scancode. **Jamais** le bouton gauche. **Pas de déplacement du curseur** : le curseur est capturé par le jeu en vue de jeu.
- **Confirmation légère avant l'appui** (6.2) : même cible `Targeted Block`, même fenêtre, joueur immobile, interface = WORLD, trame ≤ 250 ms (même seuil que la garde, par cohérence de famille, [observation-ecran.md 5.4](observation-ecran.md)).
- **Eff / Preuve** : menu `CHEST` du même coffre : `verify_observed` exige l'identité dérivée (`open_chest`, partenaire) ; titre standard accepté ([engine.py:210-214](../src/minecraftia/engine.py)).
- **Réc** : ouverture ambiguë (menu non lu, plugin refusé) ⇒ `uncertain` ; vérifier si un menu est ouvert **avant** toute fermeture ; si le menu est ouvert mais l'identité inconnue, fermer par 3.6 est permis seulement avec curseur lu vide.
- **Serveur** : un menu de plugin ou un refus du serveur donne un titre inconnu ou aucun menu : aucune relance.

### 3.6 Fermeture d'une interface (A, `close`)

- **Pré** : menu de coffre accepté, `cursor_empty` prouvé (curseur garé, relecture lisible), jamais avec une pile portée (une pile lâchée tomberait dans le monde **[à qualifier]**). Une interface inconnue ou illisible n'est pas fermée par cette action.
- **E** : Échap (touche fixe) ou la liaison `key.inventory` lue dans le profil ; le choix est configurable, Échap par défaut (aucune dépendance au clavier). Appui ≤ 80 ms.
- **Preuve** : trame distincte montrant la vue de jeu, position et caméra stables ([interactions.py:257-262](../src/minecraftia/interactions.py)).
- **Réc** : si le menu semble toujours ouvert, relire ; **ne pas** renvoyer Échap sans trame concluante, car une seconde pression en vue de jeu ouvre la pause (état vérifié ensuite par 3.1).

### 3.7 Prise puis pose d'une pile (A, primitives sous garde du clic)

Ces primitives sont d'abord des **actions de qualification** (hors catalogue de la manageuse) : elles valident la séquence de la garde avant d'en dépendre pour `transfer_exact`.

- **Séquence imposée** (Q7, [observation-ecran.md 1.11](observation-ecran.md)) : lecture curseur garé P0 ⇒ survol de la case ⇒ relecture garée ⇒ survol ⇒ `click_permission` ⇒ appui. Le `ClickSequencer` pur reçoit les trames par injection (`grab`) et produit des `ClickConfirmation` (`hovered_confirmation`, `parked_confirmation`) et un `ClickTarget` (`click_target_with_parked`), puis appelle `click_permission` avec `GetCursorInfo` pris **juste avant** l'appui. Toute étape manquante, trame > 250 ms, vignette qui change ou curseur hors cellule ⇒ refus **sans entrée** (`precondition`).
- **E** : `SetCursorPos` au centre de case (`menu_slot_centers`), puis **clic gauche physique** (boutons de menu non remappables **[à qualifier]**, indépendants de `key.attack`), appui ≤ 80 ms, relâchement garanti. Un clic droit n'est pas utilisé dans le premier lot.
- **Prise** — **Pré** : curseur vide, case source `(item, n)` lue sur la lecture garée. **Preuve** : sur une trame distincte curseur garé : case source vide, `cursor_empty = False` (pile portée prouvée par quantité ou masse, 1.20), somme des inventaires visibles diminuée de `n`.
- **Pose** — **Pré** : pile portée, case de destination vide lue (jamais une case partiellement occupée dans le premier lot : fusion et échange sortent du périmètre). **Preuve** : case de destination `(item, n)`, `cursor_empty = True`, somme conservée.
- **Réc** : après un appui, état inconnu ⇒ `uncertain`, **aucun second clic**. La relecture garée compare les inventaires à l'avant-action : trois issues seulement (rien, prise/pose faite, état autre) ; « autre » suspend. Une pile portée qui n'est pas posée est laissée au joueur (aucune fermeture tant que `cursor_empty` n'est pas prouvé).
- **Résiduel** (observation-ecran.md 1.8) : contenu qui change puis revient entre deux trames ; borné par le contrôle exact des quantités.

### 3.8 Transfert simple (A, `transfer_exact`)

Limites du premier lot, déclarées dans `capability_limits("transfer_exact")` : **pile source entière**, quantité = taille de la pile, destination avec au moins une case vide, coffre standard accepté (miroir de `transfer_slot`, [forge_control.py:22-39](../runtime/forge_control.py)).

- **Pré** ([engine.py:141-151](../src/minecraftia/engine.py)) : jour, coffre autorisé identifié (`open_chest`), curseur vide prouvé, quantités lisibles, pile source présente.
- **E** : Maj gauche (physique, Maj fixe de l'écran **[à qualifier]**, indépendante de `key.sneak`) maintenue, clic gauche sur la case (séquence 3.7), relâchement du clic **puis** de Maj. **Pas** de touche numérique (Q8).
- **Preuve** : `verify_observed` ([engine.py:187-206](../src/minecraftia/engine.py)) : variation exacte et opposée des deux inventaires, même menu, curseur vide. Sur serveur, confirmation sur ≥ 2 trames séparées de plus de 2× la latence mesurée (observation-ecran.md 4.2).
- **Réc** : variation partielle ⇒ `uncertain` et blocage ; aucune relance. Un transfert partiel (quantité < pile) viendra après qualification de 3.7, avec prise/pose de piles ; non inclus.

## 4. Adaptation au client sans modifier ses réglages

### 4.1 Table de décision

| Réglage | Lecture (lecture seule) | Usage | Si inconnu (Q5) |
| --- | --- | --- | --- |
| Raccourcis (`key_key.*`) | `ClientProfile.key_codes` ([screen_profile.py:98, 287](../src/minecraftia/screen_profile.py)) | scancode/bouton par action | **Aucune entrée de jeu** ; `unknown_keys` à la manageuse |
| Disposition AZERTY/QWERTY | `WindowsKeyboardLayout` ([client_files.py:67](../runtime/client_files.py)) | garde-fou et libellé seulement | Disposition illisible : le scancode ne change pas, un avertissement suffit |
| Sensibilité | `mouseSensitivity` | gain estimé du regard (3.4) | Gain inconnu ⇒ `look` retiré, ou calibré sur un `look` de qualification |
| Entrée brute | `rawMouseInput` | indicateur de risque pour le regard | Inconnu ⇒ `look` retiré |
| `pauseOnLostFocus` | `pause_on_lost_focus` + écran de pause lu | sortie de pause (3.1), jamais de modification | Détection à l'écran seule |
| Échelle d'interface | `gui_scale` mesurée (profil) | centres de cases, point de stationnement | `unreadable_scale` ⇒ aucune action de menu |
| `reducedDebugInfo` | profil + lignes F3 absentes | refus de toute action (Q6) | Observation seule |

### 4.2 Scancodes physiques et AZERTY/QWERTY

Minecraft nomme les touches par **position physique** ([screen_profile.py:93-96](../src/minecraftia/screen_profile.py)) : `key.keyboard.w` ⇒ scancode 0x11 sur toute disposition ; sur AZERTY c'est la lettre Z qui s'affiche **[mesuré : ZQSD affiché, 1.13]**. `SendInput` avec `KEYEVENTF_SCANCODE` ([minecraft_control.py:261-266](../runtime/minecraft_control.py)) envoie donc le bon code sans connaître la disposition. La table `KEYS` fixe du contrôleur existant n'est plus utilisée pour `ScreenControl` : les codes viennent du profil (`split_key_code`), refus si la liaison est « non liée » (`key.keyboard.unknown`). Les touches fixes (Échap, F3, Maj de menu) sont déclarées une fois dans `src/`, surchargeables par configuration.

### 4.3 Entrée brute et mouvement relatif

Avec `rawMouseInput = true`, GLFW sous Windows lit `WM_INPUT` et ignore les deltas de `WM_MOUSEMOVE` quand le curseur est verrouillé ([control-windows.md](control-windows.md#comparaison-des-méthodes-dentrée)) ; la documentation Win32 ne garantit pas que `SendInput` relatif atteigne ce chemin. **Non qualifié** : c'est le premier risque technique du regard. Procédure : un seul `look` de ±2 counts, mesure de la rotation F3, sans rien modifier dans le client ; si la rotation est nulle avec l'entrée brute active, `look` n'est **pas offert** pour ce profil (motif `raw_input_not_delivered`) et la manageuse en est informée. Il n'est ni demandé au joueur de désactiver l'entrée brute, ni contourné par un autre pilote ou HID.

**Observation en direct (2026-12-12, opérateur, hors moteur)** : sur l'instance vanilla FTB 1.20.6 (`rawMouseInput:true`, `mouseSensitivity:0.5`), des mouvements `SendInput` relatifs ont bien tourné la vue : 160 counts vers le bas ⇒ tangage 21,6° ; 280 counts vers la droite ⇒ lacet 37,8°, soit environ 7,4 counts par degré sur les deux axes (formule estimée : environ 6,7). Le risque « entrée brute non reçue » ne se présente donc pas sur ce profil ; la qualification de `look` reste à faire dans le moteur.

## 5. Exposition aux commandes `json`, `mcp` et `memory`

Décision du joueur (état.md, 2026-12-11) : **pas avant E6**. Aujourd'hui `structured` n'ouvre que la simulation ou Forge ([mc.py:22-37](../scripts/mc.py)) ; `memory` n'accepte que `--backend simulation|forge` ([mc.py:205](../scripts/mc.py)).

### 5.1 Calendrier proposé

| Étape | Condition de passage | Contenu |
| --- | --- | --- |
| E0 : maintenant | — | Aucune exposition ; `observe` reste en lecture seule. |
| E1 : lot E6.4 | Actions 1–5 qualifiées (3.1–3.6) | Nouvelle commande **`mc.py screen-session`** (hors `json`/`mcp`) : une session interactive journalisée, armée par saisie explicite, sur le modèle de `qualify-game` ([forge_control.py:169-216](../runtime/forge_control.py)), pour le chef de projet et l'opérateur. |
| E2 : lot E6.6 | `open`, prise/pose et `transfer_exact` qualifiés sur le monde de référence | `json`/`mcp` acceptent `--screen --config <fichier>` (clé `screen`) + `--hwnd`, **exclusifs** avec `--telemetry` et le simulateur. `--world` obligatoire (mémoire préfixe `screen.`). |
| E3 | Joueur d'accord après compte rendu de qualification | `memory --backend screen` (choix additif). |

### 5.2 Garde-fous

- Exposition refusée tant que `capabilities` du backend est vide (aucune action qualifiée) ; la manageuse voit `mode: observe_only` et les motifs ([screen_policy.py:221](../src/minecraftia/screen_policy.py)).
- Une capacité n'apparaît que si l'action est qualifiée **pour le profil courant** (version, chargeur, échelle, mode) ; `capability_limits` indique la qualification effective (7.4).
- Armement explicite : mêmes limites de session que la configuration (`zone`, `chests`), aucun clic gauche dans le monde, un seul processus d'entrées (mutex `Windows.lock`, [minecraft_control.py:315](../runtime/minecraft_control.py)), `stop`/F8 toujours actifs, `reset-stop` après examen de la dernière action.
- Aucun opérateur humain requis **pour la lecture**, mais les essais de qualification de l'étape E1 exigent le joueur ou un opérateur désigné au clavier (F8).

### 5.3 Impact protocole v1

**Additif seulement** : (i) `context.observation` porte déjà `mode` et `available` ; ajouter `execution` : `{backend, qualified: [{name, profile_fingerprint, mode, level}], pending}` ; (ii) `capability_limits` s'étoffe (clés nouvelles) ; (iii) valeurs de `qualification` nouvelles ; (iv) `result.code` inchangés (`precondition`, `effect_unverified`, `stopped`) ; (v) entrées de journal `maintenance` additionnelles. Aucune opération, aucun champ requis ou existant ne change : un client v1 qui ignore ces clés continue de fonctionner (même règle que Q9). Tests de compatibilité avec d'anciens clients et avec les bases SQLite existantes dans le lot qui les ajoute.

## 6. Budget de temps

### 6.1 Mesures et estimations

| Grandeur | Valeur | Source |
| --- | --- | --- |
| Lecture complète (rafale de 2 trames) | 489–982 ms, médiane 512 ms | **[mesuré]** 1.20 |
| `read_screen` seul | 0,43–0,68 s | **[mesuré]** 1.20 |
| Âge de la première trame au retour d'une lecture | 485–828 ms | **[mesuré]** 1.20 |
| Première lecture à froid | 1 515 ms (construction + imports) | **[mesuré]** 1.20 |
| `MAX_AGE` | 1,5 s ([engine.py:14](../src/minecraftia/engine.py)) | code |
| Garde du clic | capture → appui ≤ 250 ms ; appui ≤ 80 ms | Q7 |
| Capture d'une seule trame (sans lecture) | non mesurée | **[à mesurer]** (GDI 2752×1104) |
| Démarrage d'un moniteur `spawn` | 0,1–0,3 s | **[estimé]** |

### 6.2 Constats et propositions

1. **`propose` enchaîne plusieurs lectures** : `observe` initial (côté appelant), `before = self.observe()` ([engine.py:306](../src/minecraftia/engine.py)), éventuellement `confirm_proposal`, `before_execute` + `self.observe()` ([ligne 324](../src/minecraftia/engine.py)), enfin `confirm`. À ~0,5 s par lecture **[estimé]** : 3 à 4 lectures, soit 1,5–2 s avant l'entrée pour une action en mission, et le contrôle d'âge final (ligne 326) porte sur la **première** trame de `before` : marge d'environ 2× seulement (dette etat.md). Proposition : (a) `before` est remplacé par la dernière lecture déjà vérifiée par `same_evidence` quand `before_execute` a relu (changement de 3 lignes dans `propose`, discuter avec le joueur : N5) ; (b) `MAX_AGE` inchangé.
2. **Confirmation légère avant l'entrée** : l'âge de l'observation du moteur (≤ 1,5 s) est trop large pour une action de monde ou un clic. Avant chaque entrée, `ScreenControl.execute` fait **une capture seule** (pas de `read_screen`) et compare à la dernière lecture par des tests pixel bon marché sur les zones de sécurité (identité de fenêtre, empreinte de l'interface, vignette de la case, zone du bloc visé de F3), objectif **≤ 100 ms [estimé]**. Seuil d'âge pour les clics : 250 ms (Q7) ; pour les touches en monde : 500 ms (proposition, N8).
3. **Garde du clic** : la séquence P0 < survol < garée < survol < appui comprend 2 déplacements de curseur (`Windows.point` dort 50 ms, [ligne 293](../runtime/minecraft_control.py)) et ≥ 3 captures. **[estimé]** 0,3–0,6 s hors lecture P0 ; à mesurer, et à réduire par des captures seules (aucun `read_screen`) dont on ne compare que les vignettes ; sinon le seuil de 250 ms est intenable puisqu'une lecture complète seule dure 0,5 s.
4. **Démarrage** : réchauffer l'observateur à l'ouverture de session (dette etat.md : première lecture 1,5 s) et créer le moniteur de relâchement une fois par session (N9).
5. **Cibles de bout en bout [estimées, à vérifier à la qualification]** : action simple (touche) ≤ 3 s ; `look` ≤ 2,5 s ; `open` ≤ 4 s ; prise/pose ≤ 4 s ; `transfer_exact` ≤ 5 s ; hors reprise sur incertitude. Ces valeurs ne sont pas des garanties : chaque qualification enregistre p50/p95 (latence entrée → première trame modifiée, 4.2 d'observation-ecran.md) et ajuste les délais de stabilisation.

## 7. Plan de lots, qualification et risques

### 7.1 Lots (séquentiels pour les fichiers partagés ; chaque lot rend un compte rendu selon [delegation.md](pilotage/delegation.md))

| Lot | Contenu | Fichiers (nouveaux sauf mention) | Dépend de | Tests (simulation) |
| --- | --- | --- | --- | --- |
| E6.0 | Contrats purs : `InputStep`/`InputPlan`, bornes, analyse des entrées tenues, fiches d'actions, `verify_*` de B ; touches fixes configurables | `src/minecraftia/screen_input.py`, `screen_actions.py` | validation de ce document | plans attendus ; refus si liaison inconnue ; bornes (durée, maintien) ; effet attendu/absent/ambigu |
| E6.1 | `ScreenInputs` + `Windows.key_code` (ajout), moniteur par session, `ScreenControl` squelette (`validate`/`execute`/`maintain`/`guard`) ; fabrique `build_screen_control` | `runtime/screen_control.py` ; `runtime/minecraft_control.py` (ajout seulement) | E6.0 | `FakeDesktop` : ordre des étapes, relâchement après échec à chaque étape, arrêt pendant une pause d'étape, perte de focus, `SendInput` partiel ; test d'import de `src` sans `runtime` |
| E6.2 | Actions B : pause, F3, stationnement ; `maintain` | `screen_control.py`, `screen_actions.py` | E6.1 | pause lue → Échap → trame WORLD ; deuxième trame pause ⇒ pas de deuxième touche ; F3 : bascule jamais doublée ; stationnement sans clic |
| E6.3 | `ClickSequencer` et `look` (calibration) | `screen_click.py`, `screen_aim.py` | E6.2 | interface fermée entre observation et clic ; trame trop ancienne ; vignette modifiée ; relâchement après échec ; gain estimé puis mesuré, rotation nulle (entrée brute) |
| E6.4 | `open`, `close`, prise/pose, commande `mc.py screen-session` (armée) | `screen_control.py`, `scripts/mc.py` | E6.3 | `Engine` de bout en bout avec `ScriptedFrameSource` (modèle de `test_engine_screen.py`) |
| E6.5 | `transfer_exact` (pile entière) | `screen_actions.py` | E6.4 | variation exacte, partielle, curseur plein, destination pleine |
| E6.6 | Intégration : `json`/`mcp --screen`, `context.observation.execution`, `memory --backend screen`, README, control-windows.md, état | fichiers existants | E6.5 + accord joueur (5.1) | compatibilité v1, anciennes bases, parcours complet depuis l'entrée publique |

Vérifications de chaque lot : `ruff check runtime scripts src tests`, `unittest discover`, `compileall`, `pip check` ([AGENTS.md](../AGENTS.md)). Niveau de preuve : simulation pour tout lot, jusqu'à la qualification en direct.

### 7.2 Qualification en direct (opérateur au clavier, instance vanilla FTB 1.20.6, monde restauré)

Une action à la fois, dans l'ordre de la table 3.0, le chef de projet à la souris/F8 comme opérateur et l'accord du joueur obtenu avant chaque série d'entrées :

1. Pause ⇒ Échap (3.1) : 5 essais, avec et sans latence ajoutée ; 2. F3 : 5 bascules ; 3. stationnement sur coffre simple et double ; 4. `look` ±2 puis ±12 counts, avec l'entrée brute telle que le joueur l'a réglée ; 5. `close` curseur vide ; 6. `open` coffre simple, double, hors jeu de jour (refus de nuit) ; 7. prise/pose d'une pile de charbon (16) puis de torches ; 8. `transfer_exact` 16 charbons coffre ⇒ joueur et retour. Chaque essai produit une rafale de preuves (captures sous `captures/`, rapport sous `reports/`, dossiers ignorés par Git) et un compte rendu séparant simulation / poids locaux / Minecraft, avec version, chargeur et mode (solo uniquement ici).

### 7.3 Risques et parades

| Risque | Parade |
| --- | --- |
| Clic parti dans le monde (coffre refermé, vue déplacée, latence) | Garde du clic complète (3.7) ; bouton gauche jamais émis hors `target` ; `world_click_allowed = False` ; relâchement dans `finally` + moniteur ; tests dédiés |
| `SendInput` relatif ignoré avec l'entrée brute | Mesure à la qualification (4.3) ; `look` retiré si nul ; pas de contournement |
| Touche Échap/F3 doublée par latence | « Une tentative puis réobservation » ; jamais de répétition automatique |
| Lectures trop lentes pour le seuil 250 ms | Confirmation par capture seule (6.2) ; mesure ; seuil réglable (Q7) |
| Pile lâchée dans le monde à la fermeture | `close` exige `cursor_empty` prouvé |
| Perte de focus entre deux étapes | `guard` avant chaque étape ; `Windows.focus` ne s'appelle qu'avant la première entrée, jamais pendant un plan |
| Moniteur de relâchement lent à démarrer | Moniteur persistant par session (N9) |
| Variante non qualifiée (moddé, serveur) | Capacité offerte seulement pour un profil qualifié ; `qualification` explicite |
| Raccourcis atypiques (touche non liée, bouton de souris 4/5) | `unknown_keys` ⇒ aucune entrée ; table du profil, jamais de défaut supposé |

### 7.4 Table de qualification (esquisse)

`ScreenControl` tient une table `{action: [{profile_fingerprint, version, loader, mode, level, date}]}` locale (sous `reports/`, jamais versionnée). `capabilities` ne retient que les actions dont une entrée correspond au profil courant. Niveaux : `simulation` (jamais offert en jeu), `operator_trial` (offert avec opérateur), `qualified` (après série complète). Même principe que `proofs` de `ForgeControl` ([forge_control.py:45-62](../runtime/forge_control.py)).

## 8. Questions ouvertes pour le joueur

**Décision du joueur (2026-12-12) : les douze recommandations N1 à N12 sont validées telles quelles ; la proposition est validée.**
Numérotées N1 à N12 (pour ne pas les confondre avec les décisions Q1–Q10 d'observation-ecran.md), chacune porte une **recommandation** ; les décisions de produit et d'architecture sont à valider avant tout code.

N1. **Catalogue : actions d'entretien (pause, F3, stationnement) dans `RULES` ou internes ?** Interne = `maintain`, invisibles de la manageuse, journalisées (2.3 B). Dans `RULES` = ajout additif de noms de capacités (`resume`, `show_debug`, `park`) visibles et planifiables. *Recommandation* : **internes** pour E6 ; réévaluer dans E7 si la manageuse a besoin de les piloter.
N2. **Sortie de pause automatique ?** L'outil sort de la pause (Échap) de lui-même au début de la session et quand elle réapparaît, ou seulement à la demande de la manageuse/du joueur ? *Recommandation* : **automatique mais bornée** (une tentative par apparition, journalisée), seulement si l'écran de pause est lu avec certitude ; jamais sur menu inconnu.
N3. **Prise/pose de piles : primitives de qualification seulement, ou capacités du catalogue ?** *Recommandation* : **qualification seulement** en E6 ; transfert partiel via ces primitives dans un lot ultérieur, après qualification de `transfer_exact` par Maj + clic.
N4. **Limites du `transfer_exact` initial (pile entière, destination avec case vide) acceptables ?** Elles couvrent le scénario des deux coffres ([tasks/](../tasks/)) pour des piles entières ; une quantité partielle demande prise/pose. *Recommandation* : **accepter**, déclarer la limite dans `capability_limits`.
N5. **Modifier `Engine.propose` (lignes 316-326) pour que le contrôle d'âge porte sur la dernière lecture vérifiée ?** Changement d'architecture mineur de `engine.py` (dette etat.md). *Recommandation* : **oui**, avec tests de non-régression, car c'est la seule façon de garder `MAX_AGE = 1,5 s` avec des lectures de 0,5 s ; ne pas augmenter `MAX_AGE`.
N6. **F3 : fermeture et réouverture automatiques ?** F3 reste ouvert toute la session (les lectures en dépendent) et n'est refermé qu'à la demande du joueur. *Recommandation* : **ne jamais refermer** automatiquement ; s'il est rouvert à tort par une bascule parasite, le détecter et ne rien renvoyer.
N7. **Déplacement (`walk`/`navigate`) dans E6 ?** Les exclure du premier lot (3.0), car le pas exige la qualification de la touche de marche en monde, de la zone et du sommeil. *Recommandation* : **exclure du lot 1**, les ajouter en E6.7 après `look`/`open`, avec qualification d'un seul pas.
N8. **Seuil d'âge des entrées de monde (touches, clic droit) : 500 ms ?** Les clics de menu gardent 250 ms (Q7). *Recommandation* : **500 ms** de départ, réglable, à qualifier ; jamais au-dessus de `MAX_AGE`.
N9. **Moniteur de relâchement : un processus par session plutôt que par action ?** Réduit 0,1–0,3 s par action **[estimé]** mais change `run_action` (processus long, canal de commande). *Recommandation* : **un moniteur persistant par session** dans `ScreenControl` (nouveau code), `run_action` et le mode assisté restant inchangés.
N10. **Fenêtre au premier plan : `Windows.focus` automatique ?** Le premier plan peut être redonné (jamais pendant un plan, aucune touche envoyée) ; Windows peut refuser. *Recommandation* : **oui, avant le premier appui seulement**, échec explicite sinon ; jamais de `AttachThreadInput` pendant un plan.
N11. **Calendrier d'exposition (section 5.1) : `screen-session` d'abord, `json`/`mcp` après `transfer_exact` ?** *Recommandation* : **oui** ; `memory --backend screen` seulement après un parcours de bout en bout par la manageuse.
N12. **Qualification en direct : opérateur et autorisation.** Qui tient F8 pendant les essais (joueur ou chef de projet) ? Les entrées de chaque série exigent un accord explicite du joueur (précédent 1.13/1.20). *Recommandation* : **accord par série d'essais**, chef de projet en opérateur comme en 1.20, joueur disponible pour F8 ; aucun monde autre que `MinecraftIA-Qualification`.

## 9. Vérification contre AGENTS.md

- **Aucun mod, plugin, datapack, commande, droit d'opérateur** : seules les entrées Windows (`SendInput`, `SetCursorPos`) et la lecture de l'écran ; `forge/` reste hors chemin ; aucune commande du jeu n'est émise (les `/give` d'opérateur de 1.20 restent hors du moteur).
- **Réglages du client intacts** : `options.txt` lu seulement ; aucune demande de désaffecter « Attaquer », de couper l'entrée brute ou la pause à la perte de focus ; inconnues ⇒ refus ou capacité retirée (Q5).
- **Rien de codé en dur** : touches du profil, sensibilité, échelle, titres de menus de la langue du client ; les touches fixes (Échap, F3, Maj de menu) sont des constantes déclarées et surchargeables par configuration, **à qualifier**.
- **Serveur** : `reducedDebugInfo` ⇒ observation seule ; latence mesurée par effet ; menus de plugin refusés par défaut ; autres joueurs non observables (transmis à la manageuse).
- **Même circuit de validation** : toutes les origines (manageuse, agent local, mode assisté) passent par `Engine.propose` ; les actions d'entretien suivent les mêmes invariants avec leur vérification propre.
- **Dépendances** : aucune nouvelle ; numpy déjà retenu (Q1).
- **Dépôt** : aucune capture réelle, aucun actif Minecraft ; tests avec trames et `FakeDesktop` fictifs.
- **Protocole v1, mémoire, formats** : additifs seulement (5.3) ; migration non requise.

## 10. Qualification en direct de l’entretien (2026-12-12)

Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré ; code `f9d9564` ; script local `captures/qualification-e6/entretien_direct.py`, une action par appel, journaux JSON sous `captures/qualification-e6/journaux/`. Accord du joueur pour la série.

- **Sortie de pause** : décision `pause_exit` sur `pause_visible`, une Échap émise par le moteur, vue de jeu relue : effet attendu (résolu en une relecture).
- **Ouverture de F3** : décision `f3_open` sur `f3_closed`, une F3 émise, F3 lu ouvert : effet attendu. Nouvel appel : rien à faire, aucune seconde bascule.
- **Stationnement** : coffre vide ouvert, pointeur sur une case : `not_needed` (aucune case dont la lecture dépend du curseur) ; à requalifier avec des piles dans le coffre.
- **Constat** : la lecture échoue (`read_failed`) quand le jeu n’est pas au premier plan ; la décision de focus (N10) n’est donc jamais atteinte depuis l’arrière-plan. Le premier plan a été donné par l’opérateur avant chaque appel. Traité : `maintain_once(focus=True)` donne le premier plan avant la lecture (`focus_before_read`), sans entrée de jeu, sous les gardes d’arrêt, d’identité et de fenêtre réduite ; refus `focus_failed` sans tentative consommée ; aucun second focus avant l’appui (`focus_lost`). Désactivé par défaut, car le changement de fenêtre est visible du joueur ; option `--focus` du script local. Qualifié en simulation seulement.

### 10.1 Premier plan et stationnement (2026-12-12, code `c32c449`)

Même instance, même monde (non restauré entre les deux séries, modifié par l’essai précédent), accord du joueur pour la série.

- **Premier plan avant lecture** : fenêtre de Claude au premier plan, jeu en pause ; `maintain_once(focus=True)` journalise dans l’ordre focus, décision `pause_exit`, une Échap, vérification « vue de jeu » : effet attendu. `Windows.focus` obtient le premier plan depuis un processus en arrière-plan.
- **Stationnement** : 16 charbons et une torche donnés par `/give` (opérateur) ; coffre ouvert, pointeur sur la case du charbon ; décision `park` sur `cursor_over_cells`, un déplacement du pointeur, effet attendu en une relecture. Point atteint dans le bandeau du titre du coffre, à droite du titre, comme décidé par le joueur ; aucune touche ni clic.

### 10.2 Regard et clic gardé (2026-12-12, code `4b08c8f` puis correctif)

Monde restauré avant la série, accord du joueur. Le moteur a lui-même sorti la pause et ouvert F3 (`--focus`).

- **Regard, premier essai** : impulsion émise, puis preuve jugée « non distincte » et abandon. Cause : la relecture était horodatée quelques millisecondes avant l’instant exigé (fin de l’entrée + stabilisation), `time.monotonic` avançant par pas de 15,6 ms sous Windows ; et `look_by` abandonnait au lieu de relire. Correctif : attente jusqu’à l’instant exigé avec une marge de 20 ms, relectures bornées sur tout verdict « relire », jamais de renvoi.
- **Regard après correctif** : 10° vers la droite atteints en 6 impulsions bornées à 12 comptes ; 5° vers le bas en 3 impulsions ; 5° vers le haut en 3 impulsions ; chaque impulsion prouvée par F3. Gain **mesuré** 0,15 °/compte sur les deux axes (≈ 6,7 comptes par degré), égal à la formule ; la note de 4.3 (≈ 7,4) est à corriger.
- **Cohérence F3** : regard à l’horizontale, le bloc visé à ≈ 18 blocs est jugé incompatible avec la position (`inconsistent`, `target_block`) ; toute lecture est alors bloquée. F3 affiche pourtant un bloc visé jusqu’à ≈ 20 blocs : seuil à revoir.
- **Clic gardé** : 16 charbons en case d’objets 0, coffre ouvert. Le moteur gare puis survole la case ; la garde refuse sans clic (`content_changed` : case non vérifiable sur la trame survolée). La case survolée est surlignée et une info-bulle apparaît : la lecture d’une case survolée n’est pas encore prise en charge, la garde ne peut donc jamais aboutir. Refus fermé conforme ; clic non qualifié.
- **Correctif (simulation et rejeu)** : voile de survol mesuré sur captures réelles à l’échelle 4 : 0x80FFFFFF sur l’intérieur 16×16 px GUI de la case, objet et nombre compris, écart nul sur 4096 pixels. L’info-bulle ne recouvrait que le biseau de la case, ce qui rendait la case non vérifiée. La garde exige désormais que l’intérieur de la case survolée soit exactement celui de la trame garée de référence sous le voile : preuve du survol, du contenu inchangé et de l’absence de recouvrement. Rejeu : trois cases survolées réelles acceptées (charbon avec info-bulle, vide d’inventaire, vide de coffre) ; autre case, absence de voile, référence altérée d’un pixel : refusés. À qualifier en direct.

### 10.3 Clic gardé en direct (2026-12-12, code `2c8e451` puis correctif)

Même partie, accord du joueur. Regard du moteur pour recentrer la vue sur le coffre (11 impulsions, 0,0 / 20,7).

- **Prise, premier essai** : refus sans clic `stale_capture` : la dernière confirmation avait 312 ms au contrôle, car le séquenceur calculait les confirmations antérieures après l’avoir capturée. Correctif : ce travail précède la dernière capture.
- **Prise après correctif** : 16 charbons pris en case 54 par un clic gardé unique ; âges au contrôle 172 ms, puis 93 ms pour la trame prise par l’exécuteur juste avant l’appui (limite 250 ms) ; garde à relâchement 0,875 s. Effet visible : pile portée au pointeur, case 54 et barre d’objets vides. La preuve d’effet par relecture reste à E6.4 (les relectures du script, sans stationnement, ne lisent pas la case).
- **Pose d’une pile portée** : refus sans clic (`frames_discordant`) : la pile portée est dessinée sur la case survolée, dont l’intérieur ne peut égaler la référence. Poser exige une preuve propre (pile portée sur la case) ; non qualifié.
- Fermeture du coffre : la pile portée revient dans l’inventaire (vanilla).
- **Pose, correctif (simulation et rejeu)** : composition mesurée sur captures réelles à l’échelle 4 : case, voile 0x80FFFFFF sur l’intérieur, puis la pile portée posée en `(x//échelle − 8, y//échelle − 8)` px GUI, nombre compris. Preuve de pose : case vide sur la référence garée ; intérieur survolé égal au voile appliqué à la référence, recouvert exactement de la pile lue au pointeur garé ; au moins 16 px GUI de voile visibles ; tout écart refusé. Pose sur une case occupée refusée, même objet compris (non prouvé). Position de la pile tolérée à 1 px GUI (`CARRIED_TOLERANCE`), le contenu restant exact : la pile réelle apparaît décalée d’environ 1 px GUI. Rejeu : cases 0 du coffre et 54 acceptées ; contre-épreuves (autre case, pointeur hors case ou garé faux, pixel altéré, vignette retournée, voile absent) refusées. À qualifier en direct.
- **Pose en direct (code `180b714`)** : 16 charbons pris en case 54, puis posés en case 0 du coffre par un clic gardé unique ; âges au contrôle 172 ms, puis 109 ms pour la trame de l’exécuteur ; garde à relâchement 0,86 s. Effet visible : pile en case 0 du coffre, barre d’objets vide. La tolérance de 1 px GUI sur la position de la pile portée a suffi. La preuve d’effet par relecture reste à E6.4.

### 10.4 Lot E6.4 (simulation, 2026-12-12)

`open`, `close` et `look` passent par `Engine.propose` (planificateur `make_planner` sur `plan_for`, limité aux actions qualifiées) ; leur preuve est `Engine.confirm` / `Engine.reconcile`. Prise et pose restent hors catalogue (N3) : `ScreenControl.pickup_slot` / `place_slot` enchaînent lecture garée, clic gardé, stationnement, relectures distinctes et `verify_pickup` / `verify_place` (contenu de la case, curseur, quantité portée si lisible, autres cases inchangées, au plus 4 non lues). Un refus avant toute entrée rend `refused` / `precondition` sans état en attente ; une entrée émise reste incertaine et se réconcilie. `mc.py screen-session` : session d’opérateur armée par la saisie `ARMER`, journal JSONL sous `reports/`. Aucune de ces actions n’est encore qualifiée en direct par ce chemin.

### 10.5 Session d’opérateur en direct (2026-12-12, code `3efaaf3`)

Monde restauré, accord du joueur. `mc.py screen-session --focus`, armée par `ARMER`, une session par série de commandes ; configuration locale propre au monde de qualification (zone et coffre de référence, fichier ignoré), celle de `config.local.json` décrivant la zone d’une autre mission.

- `maintain pause_exit` puis `maintain f3_open` : résolus, effet attendu.
- `look 0 20.7` : interrompu à 5,3° (`unreadable`) par la cohérence F3 du bloc visé lointain (dette connue) ; rotation terminée par l’opérateur.
- `open` : refusé sans entrée (`precondition`, « capacité indisponible ») : l’observation retire `open` faute de phase du jour confirmée (règle « un coffre exige le jour confirmé », issue de la mission de la ferme à fer). La phase n’est confirmée à l’écran qu’après observation du ciel et une suite continue depuis un réveil. Décision du joueur attendue sur la portée de cette règle. Prise, pose et fermeture non essayées par ce chemin.
- **Décision du joueur (2026-12-12)** : la règle « un coffre exige le jour confirmé » est une contrainte de mission. Clé de session facultative `require_day` (défaut `true`, comportement antérieur) ; avec `false`, `open`, `walk`, `transfer_exact`, `navigate`/`target` vers un coffre, `take` et `deposit` ne demandent plus la phase ; `sleep` garde ses exigences et la priorité du lit la nuit confirmée reste. La configuration locale du monde de qualification pose `false`.
- **Reprise avec `require_day: false` (code `9281c8a`)** : `open` refusé d’abord sans entrée (main choisie tenant 16 charbons) ; après sélection d’une case vide par l’opérateur, `open` émis, coffre ouvert à l’écran, mais preuve `uncertain` : la relecture a eu lieu pendant l’animation d’ouverture (« interface changée pendant la rafale », `settle` à 0). `pickup 54` et `place 0` refusés sans clic (`stack_precondition`) : la case est lue « objet inconnu, 16 », l’objet n’étant pas identifié sans gabarit de vignette, alors que la préparation l’exige. `close` refusé sans entrée : mains non établies coffre ouvert (case choisie changée par la molette). Chaque session `screen-session` étant un processus, l’attente de preuve d’`open` n’a pu être réconciliée dans la session suivante. Coffre refermé par l’opérateur.

### 10.6 Correctifs de la session E6.4 en simulation

- `open` attend une échéance monotone avant de capturer la première rafale de preuve. Le journal donne l’instant de fin d’entrée et le délai jusqu’à cette rafale. Les captures existantes ne permettent pas de mesurer la durée de stabilisation. La valeur de départ de 150 ms, hors marge d’horloge, est une estimation à vérifier en jeu. Une rafale où l’interface change laisse l’effet en attente de preuve.
- Pour une pile sans identifiant d’objet, la prise et la pose exigent une quantité lisible et la correspondance du rendu de la pile entre les lectures garées avant et après le clic. La pose relie également la pile relue lors de la garde à celle qui a servi à la préparation. Le rejeu de deux captures client de charbon a confirmé la preuve de prise et, en inversant les trames, la preuve de pose. Les métadonnées de séquence et de temps ont été reconstituées pour ce rejeu.
- En vue de jeu, l’indice de la case choisie et l’état de la main secondaire sont conservés indépendamment de la lecture combinée des mains. Le coffre permet de relire la case grâce à cet indice. Une déclaration de mains vides exige aussi la preuve de la main secondaire, reportée de la dernière vue de jeu.
- Il reste à qualifier le parcours `open → pickup → place → close` dans un seul processus sur l’instance FTB vanilla 1.20.6 en solo, après restauration de `MinecraftIA-Qualification` et accord du joueur.

### 10.7 Qualification partielle des correctifs E6.4 en direct

Essai autorisé sur le code `40cfe66`, dans `MinecraftIA-Qualification` restauré avant lancement (22 fichiers comparés). Minecraft Java 1.20.6 vanilla en solo, instance FTB. L’opérateur a préparé 16 charbons par le chat et sélectionné une case vide. Une première tentative d’`open` a été refusée avant entrée, faute de cible F3 lisible. L’opérateur a ensuite réglé la visée à la souris et confirmé le coffre autorisé dans F3.

- `open` a été confirmé par la première rafale de preuve de la session. Sa première trame arrive **172 ms** après la fin de l’entrée, avec 150 ms de délai et 20 ms de marge d’horloge. C’est une borne observée pour cet essai. La durée minimale de stabilisation n’a pas été mesurée.
- `pickup` a confirmé la case source vide et les **16 charbons portés**, toujours sans identifiant d’objet. Une autre case est restée illisible autour du point de stationnement.
- `place` a préparé la pose de la pile, puis la garde a refusé avant clic (`stale_capture`, limite de **250 ms**). La session s’est arrêtée avant `close`. Le coffre reste ouvert et la pile est portée.
- Sur deux anciennes captures client à l’échelle GUI 4, dix mesures par opération ont donné environ 95 ms de médiane pour la confirmation du survol et 95 ms pour la relecture géométrique supplémentaire. Leur exécution successive a pris 196 ms de médiane et jusqu’à 221 ms hors capture et envoi. Le point exact du dépassement en direct reste à déterminer. Examiner la suppression de la relecture redondante tout en conservant la preuve et la limite Q7, puis restaurer le monde avant un nouvel essai autorisé.

### 10.8 Réutilisation de la lecture géométrique dans la garde du clic

La confirmation du dernier survol et la construction de la cible utilisent la même lecture géométrique, issue de la même trame. Après la lecture complète curseur garé, la garde prend toujours quatre captures distinctes, dont la dernière juste avant l’appui. Elle recoupe la géométrie, le contenu et la fenêtre, puis refuse les trames âgées de plus de 250 ms.

Sur dix rejeux avant et dix après, avec les mêmes captures client de pose à l’échelle GUI 4, le délai médian entre la remise de la trame du dernier survol et la décision de garde est passé de **203 ms à 93 ms**. Le rejeu exclut la capture GDI et l’envoi d’entrées. Le coût total et la séquence opérateur restent à vérifier en jeu.

### 10.9 Reprise en jeu après l’optimisation Q7

Essai autorisé sur le code `0be41e0`, dans `MinecraftIA-Qualification` restauré avant lancement (22 fichiers comparés). Minecraft Java 1.20.6 vanilla en solo, instance FTB. L’opérateur a préparé 16 charbons par le chat et sélectionné une case vide. Une lecture F3 a confirmé la visée sur le coffre avant d’armer `screen-session`.

- `open` et `pickup` ont été confirmés dans la même session. La première trame de la rafale qui prouve l’ouverture arrive à **172 ms** après la fin de l’entrée. La pile portée est lue « objet inconnu, 16 ».
- La garde a autorisé le clic de `place`, au seuil Q7 de **250 ms**. Le clic a été émis une fois. Deux relectures ont rendu `interface_uncertain`, puis la session s’est arrêtée avant `close` avec la preuve de pose en attente.
- Une capture passive ultérieure montre que la géométrie du coffre est reconnue et que la case source est vide. Une bande sombre recouvre le titre, vraisemblablement l’infobulle de la case de destination sous le curseur. Le lecteur publie une interface inconnue et ne demande pas le stationnement. La destination et le curseur restent non établis. Les captures et journaux sont conservés dans les dossiers locaux ignorés.
- Il reste à résoudre le stationnement après pose lorsqu’une infobulle masque le titre. L’identification du menu et la preuve de l’effet devront être rétablies avant toute nouvelle action. La durée minimale de stabilisation après `open` reste à mesurer.

### 10.10 Stationnement après une pose lorsque le titre est masqué

Après un clic de pose déjà émis, deux trames cohérentes peuvent établir la continuité d’un coffre dont le titre vient d’être recouvert. Le coffre doit avoir été identifié auparavant et le curseur doit être resté sur la case cliquée. Le moteur recoupe la géométrie, la session, la fenêtre, la position et la dimension. L’interface reste publiée comme inconnue pendant cette lecture.

Une capture distincte de l’exécuteur vérifie que le panneau et le curseur sont restés identiques avant d’autoriser un seul déplacement vers le point de stationnement. La preuve du stationnement et celle de la pose exigent ensuite une nouvelle lecture complète avec un titre de coffre accepté, la case de destination et le curseur. L’effet reste en attente si ces preuves manquent.

Le rejeu des captures du dernier essai permet de vérifier la continuité sur la bonne case avec une ancre de coffre reconstituée. La séquence complète avec infobulle après la pose a été vérifiée dans une seule `screen-session` simulée. La qualification en jeu reste à faire.

### 10.11 Refus du stationnement sur la dernière trame en jeu

Essai autorisé le 2026-12-13 sur `b91540a`, dans `MinecraftIA-Qualification` restauré avant l’entrée en jeu (22 fichiers comparés). Minecraft Java 1.20.6 vanilla en solo, instance FTB, configuration dédiée avec `require_day: false`.

- Dans une seule `screen-session`, `open` a été confirmé par une rafale dont la première trame arrive **172 ms** après l’entrée. `pickup` a prouvé la prise des 16 charbons sans identifiant d’objet. Une autre case est restée illisible autour du stationnement.
- Le clic de `place` a été émis une fois. La lecture de continuité a atteint le contrôle de l’exécuteur, qui a rendu `park_context_changed` avant tout déplacement. Le refus est journalisé 703 ms après la fin du clic. Le motif regroupe plusieurs vérifications et ne désigne pas le champ divergent.
- Dans le même processus, `reconcile` est resté suspendu après deux lectures `interface_uncertain`. `close` n’a pas été envoyé. Une rafale passive ultérieure retrouve le titre masqué et la case source vide. Six comparaisons de trames au repos ont trouvé le panneau, l’identité de fenêtre et le curseur identiques. Elles ne couvrent pas la transition du clic ni la trame d’exécution refusée.
- Avant un nouvel essai, distinguer les motifs de refus de la confirmation et enregistrer les preuves nécessaires au diagnostic dans les dossiers locaux ignorés. La garde de déplacement et les preuves Q7 et Q10 restent nécessaires. Rejouer la séquence après restauration du monde et nouvel accord du joueur.

### 10.12 Diagnostic discriminant du refus de stationnement (simulation)

Sur `8fa1cda`, sans entrée en jeu. Le code publié reste `park_context_changed` ; `ParkRefused` (sous-classe d’`InputRefused`) nomme le contrôle en échec dans `check` : pour la confirmation de l’exécuteur `park_window_changed`, `park_window_state`, `park_cursor_changed`, `park_frame_order`, `park_read_stale`, `park_panel_changed` ; pour la décision, les contrôles de contexte (`park_window_*`, `park_session_changed`, `park_world_changed`) puis `park_interface_state`, `park_read_order`, `park_read_stale`, `park_problems`, `park_menu_identity`, `park_geometry`. Mêmes conditions et même ordre qu’avant. L’entrée `aborted` du journal porte un champ additif `data` (valeurs scalaires : `seq` et âges des trames, champs du curseur différents, pixels, boîte et écart maximal du panneau, état de la fenêtre). Option `screen-session --trace-dir` (sous-dossier de `reports/` ou `captures/`, validé avant la construction) : trames de décision et refusée en PNG, sans dépendance.

Rejeu des captures passives existantes : `CursorState` n’a que `showing` et `client_xy`, identiques sur les 10 trames ; le panneau est identique au pixel près au repos ; l’âge de la lecture (≤ 703 ms) reste sous `MAX_AGE` (1,5 s). Restent possibles un changement du panneau pendant la transition du clic ou une perte de premier plan à l’instant de la trame. Aucune correction de garde avant une trace en jeu.

### 10.13 Séquence E6.4 complète en direct

Essai autorisé le 2026-12-13 sur `4c90eb9`, dans `MinecraftIA-Qualification` restauré (22 fichiers identiques à la référence). Minecraft Java 1.20.6 vanilla en solo, instance FTB, configuration dédiée avec `require_day: false`. Préparation par l’opérateur : sortie de pause et F3 par une `screen-session`, puis regard vers le coffre simple, 16 charbons par `/give` et sélection d’une case vide de la barre par la molette.

Une seule `screen-session --focus --trace-dir reports/…` :

- `open` confirmé ; première trame de la rafale de preuve à **172 ms** après l’entrée (stabilisation demandée 150 ms).
- `pickup 54` : stationnement, clic gardé (vignette anonyme ×16), puis preuve : case source vide, pile portée, autres cases inchangées (1 case non lue).
- `place 0` : clic gardé, puis stationnement sous titre masqué accepté (`masked_title_after_place`) 640 ms après le clic, puis preuve : pile dans la destination, curseur vide, autres cases inchangées (1 case non lue).
- `close` confirmé, mains vides en vue de jeu ; aucun effet en attente à la fin.

Le refus de la section 10.11 ne s’est pas reproduit : aucune trace écrite. Sa cause reste inconnue (intermittente) ; les motifs précis et `--trace-dir` la désigneront s’il réapparaît. Une seule exécution complète : la répétabilité reste à établir.

### 10.14 Répétabilité de la séquence E6.4

Série autorisée le 2026-12-13 sur `33fbb0a` : trois essais, chacun après fermeture propre du jeu (fermeture de la fenêtre, sauvegarde du monde), restauration de `MinecraftIA-Qualification` (22 fichiers identiques à la référence) et relance de l’instance FTB par l’opérateur. Même préparation et même `screen-session --focus --trace-dir` qu’en 10.13.

| Essai | `open` (1re trame) | `pickup 54` | `place 0` (stationnement après le clic) | `close` |
| --- | --- | --- | --- | --- |
| 10.13 | confirmé, 172 ms | prouvé, 1 case non lue | prouvé, 640 ms, 1 case non lue | confirmé |
| 1 | confirmé, 172 ms | prouvé, 1 case non lue | prouvé, 640 ms, 1 case non lue | confirmé |
| 2 | confirmé, 172 ms | prouvé, 1 case non lue | prouvé, 688 ms, 1 case non lue | confirmé |
| 3 | confirmé, 172 ms | prouvé, 1 case non lue | prouvé, 672 ms, 1 case non lue | confirmé |

Quatre séquences complètes consécutives sans refus ni trace écrite ; aucun effet en attente en fin de session. Le refus de 10.11 (`b91540a`) ne s’est pas reproduit et reste inexpliqué ; les motifs précis et `--trace-dir` restent le moyen de le désigner s’il revient. Le délai de la première trame d’ouverture est constant (172 ms) : il reflète le délai demandé plus la marge et le pas d’horloge, pas une durée de stabilisation mesurée.

### 10.15 Lot E6.5 : `transfer_exact` par pile entière (simulation)

Sur `dbfbfcc`, sans entrée en jeu. `ScreenControl.transfer_slot` exécute un Maj + clic gauche gardé (garde Q7, stationnement, preuve par relecture garée, chemin du titre masqué) ; le moteur l’atteint par `Engine.propose` (`resolve_transfer_source` : première pile source de quantité exacte, sinon refus avant entrée) et la session d’opérateur par `transfer <case>`, qui accepte aussi une pile anonyme (vignette et quantité).

- Refus avant entrée : menu non lu ou case hors menu, source vide ou non lue, curseur non prouvé vide, aucune case **lue vide** dans l’inventaire de destination (`destination_full`), contexte anonyme non confirmé.
- Règle de remplissage retenue : celle de Minecraft (fusion dans les piles identiques, puis première case vide, ordre inversé vers le joueur) n’est pas devinée ; l’outil exige une case vide lue et accepte à la preuve toute arrivée **exacte** (somme arrivée égale à la pile, au plus une case vide remplie, source vidée, autres cases inchangées dans la limite `MAX_UNREAD_SLOTS`). Une destination pleine de piles identiques partielles est refusée (prudence).
- Partiel (`transfer_partial`, `transfer_mismatch`), pile portée après le clic (`cursor_not_empty`) ou fusion anonyme non prouvable (`merge_unproven`) : suspension ; rien de changé : `transfer_absent`. Aucun verdict n’autorise un renvoi.
- `transfer_exact` rejoint les actions de la session d’opérateur, libellé « simulation seulement : à qualifier en direct ». Protocole v1 inchangé ; `json`, `mcp` et `memory` n’exposent toujours pas le backend écran.

À qualifier en jeu : Maj tenue pendant la garde, ordre réel de remplissage dans les deux sens, cases non lues après transfert, 16 charbons coffre → joueur puis retour.

### 10.16 `transfer_exact` qualifié en direct

Essai autorisé le 2026-12-13 sur `a026d35`, dans `MinecraftIA-Qualification` restauré (22 fichiers identiques), instance FTB relancée par l’opérateur. Minecraft Java 1.20.6 vanilla en solo, configuration dédiée avec `require_day: false`, réglages du client inchangés (AZERTY, entrée brute, pause à la perte de focus).

Une seule `screen-session --focus --trace-dir` : `open`, `pickup 54`, `place 0` (les 16 charbons dans la case 0 du coffre), puis `transfer 0`, `transfer 62` et `close`, tous confirmés ; aucun effet en attente à la fin.

- `transfer 0` (coffre → joueur) : Maj + clic gardé (vignette anonyme ×16), stationnement, puis preuve : source vidée, curseur vide, pile arrivée exactement dans une case vide, autres cases inchangées. La pile est arrivée dans la **dernière case de la barre d’objets** (indice 62), conformément au remplissage en ordre inversé vers le joueur.
- `transfer 62` (joueur → coffre) : même preuve ; la pile est revenue dans une case vide du coffre.
- Délais : de la fin du clic à la preuve, 2,7 s puis 3,0 s (stationnement et relecture garée compris). Aucune case non lue signalée à la preuve.

Restent à qualifier : la fusion dans une pile identique, une destination sans case vide, les piles identifiées par objet et le chemin `Engine.propose` (lecture complète des deux inventaires).

### 10.17 Lot E6.6 : `json --screen` et `mcp --screen` (simulation)

Décisions du joueur (2026-12-13) : exposer le backend écran à `json` et `mcp` derrière `--screen`, en suivant la ligne E2 de la section 5.1 ; la commande `memory` n’expose toujours pas l’écran.

- `--screen --config <fichier>` (clé `screen`) et `--world` obligatoire ; mémoire des missions sous le monde `screen.<world>` (même mécanisme que `forge.` et `simulation.`, sans changement de schéma). Exclusif avec `--telemetry`, `--scenario` et `--qualified-trial`. Armement : l’entrée standard portant le protocole, il équivaut à `--screen` explicite, clé `screen` et fenêtre choisie sans ambiguïté, vérifiés avant toute lecture ou entrée.
- Même circuit que les autres origines (`Engine.propose`). Opérations durables disponibles (`mission_*`, `delegate`, `execute`, `request_*`) ; `mission_advance` refusé (`missing_capabilities` : marche et navigation non exécutées par ce backend).
- Ajout additif `context.observation.execution` (présent seulement avec un `ScreenControl`) : par capacité, `executable`, `offered`, `backend`, `level` (`direct`, `simulation`, `none`), `reference` de section et `detail`, sans coordonnées ni chemins. `transfer_exact` y figure en `simulation` : le clic gardé est qualifié en direct (10.16), pas le chemin du catalogue.
- Garde-fous : F8 ou fichier d’arrêt avant chaque requête, verrou d’entrées unique et relâchement garanti à la sortie, journal `reports/screen-json-*.jsonl` ou `screen-mcp-*.jsonl`, refus avant entrée, effet non prouvé bloquant jusqu’à `request_reconcile`, aucun renvoi.
- Stationnement interne avant lecture (`auto_park`, actif seulement sous `--screen`) : un `maintain_once(only="park")` quand le coffre est lu ouvert avec des cases cachées sous le curseur ; jamais en vue de jeu, ni avec un effet en attente ou une suspension.
- `engine.py` reçoit trois crochets facultatifs (`observe_idle`, `before_reconcile`, `after_reconcile`) que seuls `ScreenControl` définit ; simulation et Forge inchangés. Le test qui figeait l’absence d’exposition est remplacé par `test_the_public_commands_expose_execution_only_behind_screen_and_memory_never`.

À qualifier en jeu : parcours complet par un client JSON ou MCP, stationnement automatique avant lecture, `transfer_exact` par le catalogue (objets identifiés), `request_reconcile` après un clic réel sans preuve, délai de 1,5 s entre `state` et l’action, mémoire alimentée par des observations réelles.

### 10.18 Premier essai d’E6.6 en direct

Essai autorisé le 2026-12-13 sur `b7209f8`, dans `MinecraftIA-Qualification` restauré (22 fichiers identiques), instance FTB relancée par l’opérateur. Préparation par l’opérateur : entretien par `screen-session`, regard vers le coffre, 16 charbons par `/give`, case vide sélectionnée. Une manageuse minimale (script local) parle à `mc.py json --screen --world MinecraftIA-Qualification` par JSON Lines.

- Armement et lecture : `state` lu en vue de jeu ; `mission_create` et `mission_define` (critères `open`, `transfer_exact` dépôt de 16 charbons, `close`, retour en vue de jeu) acceptés ; mémoire sous `screen.MinecraftIA-Qualification`.
- `mission_execute open` : **confirmé** (ouverture prouvée par la rafale).
- Stationnement interne : à la lecture suivante, coffre ouvert et cases sous le curseur, `auto_park_before_read` puis stationnement prouvé (`parked`, effet attendu), sans bouton.
- `mission_execute transfer_exact` : **refusé avant toute entrée** (`precondition`, « capacité indisponible ») : les charbons sont lus comme pile anonyme (vignette et quantité), et le chemin du catalogue exige des objets identifiés. `request_reconcile` sans effet en attente ; `mission_verify` rend les critères non atteints.
- La séquence s’est arrêtée là ; le coffre a été refermé par l’opérateur (Échap). Une `screen-session` lancée dans un nouveau processus a refusé `close` (mains non établies coffre ouvert, dette connue).

Conclusion : le circuit public `json --screen` (armement, mission, exécution par le moteur, stationnement interne, refus avant entrée) fonctionne en jeu ; le transfert par le catalogue est bloqué par l’identification des objets à l’écran, à traiter avant de qualifier un parcours de mission complet.

### 10.19 Mission complète par `json --screen` avec identification par gabarits

Essai autorisé le 2026-12-13 sur `6b089cd` augmenté d’un correctif du moteur (commité avec ce bilan), Minecraft Java 1.20.6 vanilla en solo, instance FTB, `MinecraftIA-Qualification` restauré, échelle 4. Configuration de qualification augmentée de `client_jar` (copie locale ignorée). Préparation par l’opérateur : entretien, regard vers le coffre, 16 charbons par `/give`. Manageuse minimale locale par JSON Lines.

- Premier passage : `mission_execute open` refusé avant toute entrée parce que les identifiants de requête `r-*` existaient déjà dans la mémoire du monde (mission de 10.18) — comportement attendu, l’identifiant d’une requête est durable.
- Deuxième passage : `open` refusé avant toute entrée (« la lecture a expiré avant l’envoi »). Cause : avec `mission_execute`, le moteur relit l’écran après l’enregistrement de la proposition, puis bornait l’âge de la lecture **précédente** ; une lecture dure ≈ 0,75 s à 2752 × 1104 en vue de jeu (≈ 1,6 à 1,9 s pour la première), donc deux lectures dépassent 1,5 s. Correctif (`engine.py`) : la relecture de même preuve devient la lecture de référence, comme le fait déjà la branche de confirmation ; test qui échoue sans le correctif (`test_engine_forge`).
- Troisième passage : `open`, `transfer_exact` (dépôt de `minecraft:coal` ×16, objet identifié par gabarit unique), `close` **confirmés** ; `mission_verify` rend les quatre critères confirmés et `mission_status` passe à `confirmed`. Journal du backend : `open_emitted`, `first_proof_burst`, puis `slot_guarded`, `slot_clicked`, `transfer_done`. Capture finale : barre rapide vide, vue de jeu.

Conclusion : le parcours public de bout en bout (manageuse → `json --screen` → moteur → clic gardé → preuve → vérification de mission) est qualifié en direct pour un dépôt d’objet plat identifié, à l’échelle 4. Restent le retrait (`take`), les échelles 2 et 3, les autres objets de la série 1, `mcp --screen` et le niveau `transfer_exact` de `context.observation.execution`, encore `simulation`.

### 10.20 Dépôt puis reprise par `json --screen` et `mcp --screen`

Essai autorisé le 2026-12-13 sur `e8e12e0`, Minecraft Java 1.20.6 vanilla en solo, instance FTB relancée par l’opérateur, `MinecraftIA-Qualification` restauré, 2752 × 1104, échelle 4, gabarits actifs (`client_jar`, copie locale de la configuration). Préparation par l’opérateur : entretien, regard vers le coffre, 16 charbons par `/give`. Une manageuse minimale locale enchaîne, dans un seul processus, `mission_create`, `mission_define` (quatre effets et le retour en vue de jeu), puis `state` et `mission_execute` pour `open`, `transfer_exact` dépôt de `minecraft:coal` ×16, `transfer_exact` reprise du même objet, `close`, et enfin `mission_verify` et `mission_status`. Le même script passe ensuite par `mcp --screen` (`initialize`, `tools/call` sur les outils `minecraftia_*`), dans l’état laissé par le premier passage.

| Transport | `open` | dépôt | reprise | `close` | Vérification |
| --- | --- | --- | --- | --- | --- |
| `json --screen` | 0,75 s | 1,68 s | 1,83 s | 0,66 s | cinq critères confirmés, mission `confirmed` |
| `mcp --screen` | 0,79 s | 1,70 s | 1,67 s | 0,58 s | cinq critères confirmés, mission `confirmed` |

Durées : appel complet `mission_execute`, preuve comprise. Capture finale : 16 charbons revenus dans la dernière case de la barre (remplissage inverse vers le joueur, comme en 10.16), vue de jeu.

Conclusion : `transfer_exact` est qualifié en direct par le catalogue dans les deux sens, par les deux transports publics, pour un objet plat identifié à l’échelle 4. Restent les échelles 2 et 3, d’autres objets, la fusion dans une pile identique, une destination sans case vide, et le passage de `transfer_exact` au niveau `direct` dans `context.observation.execution`.


### 10.21 Nouveau processus sur un coffre déjà ouvert : règle des mains (simulation)

Constat en direct (10.18, 10.20) : un processus lancé coffre ouvert refusait toute lecture (`Champs non validés (masked) : empty_hands`), car les mains vides ne sont établies qu’en vue de jeu puis reportées dans le menu.

**Ce que chaque opération exige vraiment.**

| Opération | Lit les mains ? | Exige |
| --- | --- | --- |
| `open`, `sleep` | oui, en vue de jeu (garde `reading.empty_hands is True`) | mains vides établies, inchangé |
| `close` | non | menu de coffre, curseur vide lu dans le menu |
| `transfer_exact` | non (Maj + clic sur une case lue) | identité du coffre ouvert, curseur vide, cases lues |
| `state` | non | champs du monde ; mains seulement en vue de jeu |

**Règle.** `ScreenObservation.to_engine` n’exige `empty_hands` qu’en vue de jeu. Sous un menu, un champ non établi (qualité `masked` ou `unreadable` : nouveau processus, case choisie illisible) est publié inconnu, `reading.empty_hands = null`, au lieu de refuser toute l’observation ; il n’entre alors ni dans les champs requis ni dans la provenance. Une valeur établie reste validée comme avant, et une qualité `stale` ou `inconsistent` refuse toujours. Le masque de capacités (`screen_policy.REQUIRED`) est inchangé : `open` et `sleep` restent retirés tant que les mains ne sont pas établies, et `close` n’a jamais dépendu d’elles.

**Pourquoi c’est sûr.** Aucune entrée n’est ajoutée : les mains inconnues ne sont jamais prises pour vides (le champ du monde reste non établi, seul le moteur reçoit `null`) ; `open` et `sleep` exigent la vue de jeu et `is True`. Un nouveau processus ne connaît pas non plus le coffre ouvert (identité dérivée de la visée en vue de jeu) : `transfer_exact` reste retiré (`menu.open_chest` masqué) et refusé par le moteur (`open_chest` inconnu), donc le seul effet permis est `close`, sur curseur vide lu dans le menu. Le plan de `close` n’émet que Échap, vérifié ensuite par le retour en vue de jeu, où les mains sont relues à l’écran.

**Règle de démarrage du moteur (décision du joueur, option B).** `Engine.observe` exigeait, pour la première lecture d’une session, la vue de jeu à l’origine. Désormais, tant que `started` est faux : une lecture en vue de jeu à l’origine démarre la session comme avant ; une lecture sur l’écran `coffre`, `check_state` conservé (zone, dimension, immobilité) et position à l’origine, est rendue **sans poser `started`** (seul `close` est offert, l’identité du coffre étant inconnue) ; tout autre écran (pause, autre menu) ou toute position hors zone ou hors origine reste refusé (« Le démarrage exige la vue de jeu à l’origine configurée »). Le démarrage complet attend donc une lecture en vue de jeu à l’origine, après la fermeture. `state.Reading.empty_hands` est annoté `bool | None`.

À qualifier en jeu : lecture d’un coffre déjà ouvert par un nouveau processus (`reading.empty_hands` nul, `open_chest` nul), puis `close` confirmé par le retour en vue de jeu, mains relues, et démarrage complet.

### 10.22 Nouveau processus démarré coffre ouvert, en direct

Essai autorisé le 2026-12-13 sur `b3c0c33`, Minecraft Java 1.20.6 vanilla en solo, instance FTB relancée par l’opérateur, `MinecraftIA-Qualification` restauré, échelle 4, gabarits actifs. Préparation par l’opérateur (entretien, regard vers le coffre, 16 charbons), puis `open` par une `screen-session` (premier processus, confirmé). Un second processus `json --screen` démarre alors coffre ouvert :

- `state` lisible dès la première requête : écran `coffre`, `empty_hands` `null`, `open_chest` `null` ;
- `execute open`, `sleep` et `transfer_exact` (dépôt de 16 charbons) : **refusés avant toute entrée** (« capacité indisponible dans cette session ») ;
- `execute close` : **confirmé** ; lectures suivantes en vue de jeu, `empty_hands` `true` (démarrage complet).

Conclusion : la règle de la section 10.21 (mains inconnues publiées `null` sous un menu, option B du démarrage) est qualifiée en direct pour ce scénario.

### 10.23 Piles non identifiées voisines (ID3), en direct

Essai autorisé le 2026-12-13 sur `31e32c1`, Minecraft Java 1.20.6 vanilla en solo, instance FTB, `MinecraftIA-Qualification` restauré, échelle 4, gabarits actifs (`config-identification.json`). Préparation par l’opérateur : 16 charbons dans la barre d’action, une épée en fer enchantée et 8 charbons à reflet forcé (`enchantment_glint_override`) dans l’inventaire principal. Mission par `json --screen` :

- `open` : **confirmé** ; mains vides en vue de jeu ;
- `transfer_exact` (dépôt de 16 charbons) : **refusé avant toute entrée**, motif `item_unidentified` : « 2 pile(s) non identifiée(s) (unknown × 2) ne peuvent pas être écartées comme minecraft:coal » ;
- `close` : **confirmé**.

Conclusion : la règle de sûreté d’ID3 tient en direct : les deux piles anonymes n’ont pas de candidats établis (`unknown`), le stock de charbon n’est donc pas établi et le refus a lieu sans entrée. Le cas où une pile anonyme est écartée (candidats lus qui excluent l’objet, gabarit de l’objet confirmé) n’a pas été produit en jeu : à qualifier avec un objet plat dont les gabarits se lisent mais ne correspondent pas. `context.observation.identity` est publié par l’opération `context` (et non `state`, que lisait le premier script). Relevé dans un second essai (monde restauré, même préparation, coffre ouvert) : `{"sources": ["learned", "templates"], "menu": true, "identified": 1, "unidentified": 2, "unidentified_by_reason": {"unknown": 2}, "unread": 0}`, cohérent avec le refus.

### 10.24 Survol d'identification (ID4), en simulation

Lot ID4 de [identification-objets.md](identification-objets.md), sans entrée réelle ni Minecraft. `ScreenControl.hover_slot(case)` est la primitive de survol, au même circuit de validation que le clic gardé.

- **Séquence.** Le séquenceur exige une lecture récente et garée, un menu accepté, une case vérifiée et occupée et un curseur prouvé vide. Un déplacement gardé mène à la case. Une trame distincte confirme le menu, la position du pointeur et la même vignette sous le voile du survol. Après la lecture de l’infobulle, un déplacement gardé regare le pointeur et une nouvelle lecture confirme le point de stationnement et le contexte. La garde géométrique du retour accepte un titre recouvert. Si la capture ou la lecture d’infobulle échoue après le déplacement, le retour est tenté sous les mêmes gardes. Un arrêt d’urgence, une perte de focus ou un menu devenu illisible peuvent empêcher ce retour. Le survol ne presse aucun bouton ni aucune touche.
- **Repérage de l'infobulle.** Bande de liseré haut violet près du curseur : bord gauche à 12 px GUI à droite du curseur (positionneur par défaut de vanilla), ou bord droit à 12 px à gauche s'il déborde ; toute hauteur de la fenêtre de recherche (±40 px GUI) ; **un seul cadre**, sinon `ambigu`. Le cadre est ensuite vérifié sur ses quatre côtés, ses couleurs et l'avance de ses glyphes (`_read_common_tooltip`) : un repérage faux ne produit jamais un nom. Mesuré seulement à l'échelle 4 en 1.20.6 (texte commun, une ligne) ; autres échelles, raretés (couleurs), infobulles à plusieurs lignes (F3+H, enchantements) : illisibles, donc refus. **À qualifier en jeu.**
- **Confirmation (I4).** Le transfert du catalogue revalide l’objet, la quantité et le contexte demandés à partir de la lecture garée. Avec `mutating` (défaut), une source identifiée par gabarits seuls exige un nom d’infobulle qui désigne exactement l’objet dans le fichier de langue. `ambiguous` réserve la confirmation aux identités pour lesquelles plusieurs gabarits correspondaient et `never` la désactive. Le transfert réutilise la lecture garée obtenue après le survol, avec la même pile et le même contexte. Une pile source remplacée, une infobulle non confirmée ou un retour au stationnement sans preuve font refuser le transfert avant le clic.
- **Apprentissage (I5).** La commande d’opérateur `learn` survole des piles non identifiées de quantité connue. Elle limite les tentatives à `max_hover_per_read` par appel et à 12 pour la session opérateur. Chaque empreinte inconnue n’est tentée qu’une fois. L’empreinte doit correspondre sur les lectures garées avant et après le survol et l’infobulle doit donner un nom connu et unique. Une calibration apprise est enregistrée atomiquement au format 1 avant d’être adoptée.
- **Journal.** Les entrées `hover` indiquent l’indice de case, le motif et le résultat de la lecture du nom. Les coordonnées restent dans les données locales de qualification. Un refus avant clic est signalé au moteur par `InputRefused`. L’arrêt d’urgence remonte par `Stopped`.

Les 59 tests d’ID4 dans `tests/test_screen_hover.py` incluent le remplacement de la pile, l’échec après déplacement, le refus d’un retour hors du point prévu, la perte de focus, l’arrêt, le titre masqué et l’apprentissage avec rechargement. Les parcours publics `json --screen`, `mcp --screen` et `screen-session` ont aussi été vérifiés avec des entrées simulées. En jeu, restent à mesurer la position, la lisibilité et la durée du survol aux échelles 2, 3 et 4, ainsi que le retour au stationnement. La qualification doit couvrir une infobulle qui masque le titre, les noms ambigus de 1.20.6, `learn` avec redémarrage et les transferts avec `mutating` par JSON et MCP.

### 10.25 Premier survol ID4 en jeu à l’échelle 4

Essai autorisé le 2026-12-13 sur `a78df6b`, Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde `MinecraftIA-Qualification`. La restauration a confirmé l’identité des 22 fichiers de la référence. Résolution cliente native de 2752 × 1104, échelle graphique effective 4 et langue `en_us`. L’opérateur a utilisé `/give` pour préparer 16 charbons dans la première case de la barre rapide et a sélectionné une case vide. La première visée gardée a rencontré une cible F3 incohérente. L’opérateur a ajusté la vue puis le moteur a confirmé l’ouverture du coffre. Une lecture distincte a établi que le menu était ouvert avant le stationnement.

- **Survol et retour.** `screen-session` a exécuté trois `hover 54` sur la même pile. Chaque survol a prouvé la position du pointeur sur la case et son retour au point de stationnement par une nouvelle lecture. Durées complètes respectives de 0,664 s, 0,659 s et 0,650 s, du début de `hover_slot` à la preuve de retour. Le coffre a ensuite été fermé avec confirmation et Minecraft a été fermé.
- **Lecture de l’infobulle.** Les trois survols aboutissent à `tooltip_unreadable` avec « liserés de l’infobulle à une ligne non vérifiés ». Le repérage produit le même candidat à chaque fois. Son origine est décalée de 10 px GUI vers la droite et de 12 px GUI vers le haut par rapport au curseur. Ce candidat est une région tronquée.
- **Diagnostic hors jeu sur la première trame.** Le liseré supérieur passe dans la plage de couleur attendue sur deux segments de 64 et 32 px natifs, séparés par un écart de 8 px. Le premier segment s’arrête au milieu du texte et sa fin devient à tort le bord droit proposé. La relecture des glyphes dans une région mesurée séparément lit `Coal`. Même avec cette région, les liserés gauche et haut sortent par endroits de la plage de couleur et font échouer le contrôle complet.

Le déplacement et le retour sont établis pour cette pile et cette interface. La lecture automatique du nom ne passe pas. La confirmation ID4 avec `mutating` et l’apprentissage avec `learn` restent à qualifier. Les trames, mesures brutes et journaux restent dans les dossiers locaux ignorés.

### 10.26 Lecture de l’infobulle après correction

Le lecteur vérifie les quatre liserés avant de retenir un candidat. Il accepte la géométrie à liseré supérieur continu sur toute la largeur du cadre observé en 10.25, ainsi que celle dont le liseré supérieur s’arrête à la largeur du texte. Il exige un cadre unique et conserve les contrôles d’encre, d’ombre, de silhouette et d’avance des glyphes. En rejeu passif, les trois anciennes trames survolées rendent `Coal` et les trois trames garées ne donnent aucun nom dans la zone de recherche.

Nouvel essai autorisé le 2026-12-13 sur `0db9a3e` augmenté du correctif consigné avec ce bilan. Même instance FTB Minecraft Java 1.20.6 vanilla en solo, monde `MinecraftIA-Qualification` restauré et égal à sa copie de référence (22 fichiers comparés), fenêtre cliente 2752 × 1104, échelle 4, langue `en_us`. La pile de 16 charbons a été préparée par `/give`. L’ouverture du coffre et une lecture distincte du menu ont précédé le stationnement.

- Les trois `hover 54` ont rendu `tooltip_read`, nom `Coal`, et prouvé le retour du pointeur. La région du texte mesure 92 × 36 px natifs. Son origine est décalée de 12 px GUI vers la droite et de 12 px GUI vers le haut par rapport au curseur.
- Les cycles de survol, lecture et preuve de retour ont pris 0,804 s, 0,768 s et 0,802 s. La fermeture du coffre a été confirmée et Minecraft a été fermé après l’essai.

La lecture est qualifiée pour cette infobulle et cette variante. La mission avec confirmation par infobulle (`mutating`), l’apprentissage `learn` avec rechargement et les autres objets ou échelles demandent leurs propres essais. Les preuves brutes restent dans les dossiers locaux ignorés.

### 10.27 Mission `json --screen` avec confirmation par l’infobulle

Essai autorisé le 2026-12-13 sur `61bd661`, Minecraft Java 1.20.6 vanilla en solo, instance FTB, `MinecraftIA-Qualification` restauré (22 fichiers comparés), échelle 4, langue `en_us`, `config-identification.json` avec `confirm_by_tooltip` au défaut `mutating`. Préparation par l’opérateur : entretien, regard vers le coffre, 16 charbons en barre d’action. Manageuse minimale `aller_retour.py json` depuis un processus neuf : `mission_create`, `mission_define` (quatre effets d’action et la vue de jeu), puis `mission_execute` pour chaque étape.

| Étape | Durée de la requête | Résultat |
| --- | --- | --- |
| `open` | 0,72 s | confirmé ; première trame de preuve à 172 ms |
| `transfer_exact` dépôt de 16 charbons | 2,20 s | survol de la case 54, `tooltip_confirmed` (« l’infobulle nomme minecraft:coal »), garde, clic, `transfer_done` |
| `transfer_exact` reprise de 16 charbons | 2,13 s | survol de la case de coffre 0, `tooltip_confirmed`, garde, clic, `transfer_done` |
| `close` | 0,51 s | confirmé |

`mission_verify` : les cinq critères sont confirmés et `mission_status` vaut `confirmed`. Journal du backend (`reports/`, local) : pour chaque transfert, `slot_hover`, `tooltip_read`, `tooltip_confirmed`, puis `slot_guarded`, `slot_clicked` et `transfer_done` ; la confirmation précède le clic d’environ 0,65 s et le survol complet (déplacement, lecture du nom, retour) dure ≈ 0,48 s. Chaque effet est prouvé par une observation distincte après le clic.

Conclusion : la confirmation I4 par l’infobulle est qualifiée dans le parcours public `json --screen` pour le charbon, à l’échelle 4, dans les deux sens. Restent `learn` et sa réutilisation après redémarrage, et le parcours `mcp --screen` avec `mutating`.

### 10.28 Apprentissage par `learn`, réutilisation et mission `mcp --screen`

Essai autorisé le 2026-12-13 sur `94db983`, mêmes conditions que 10.27 (monde restauré, échelle 4, `en_us`, `config-identification.json`, `mutating`). Préparation par l’opérateur : 16 charbons en barre d’action et 5 pierres (`minecraft:stone`, bloc rendu en 3D, hors gabarits) dans l’inventaire principal ; aucun fichier `icons-*.json` n’existait.

1. **Apprentissage.** `screen-session` (`open`, `learn 5`, `close`) : `open` et `close` confirmés ; `learn 5` rend `learned` après une tentative (case 27 → `minecraft:stone`, budget restant 11). Le fichier de calibration est créé dans le dossier local `reports/screen/` au **format 1** (`icon-exact-1`, profil, géométrie, échelle 4, une empreinte, aucune collision).
2. **Réutilisation après redémarrage.** Nouveau processus `json --screen`, coffre ouvert : `context.observation.identity` vaut `sources` `learned` et `templates`, **2 identifiées, 0 non identifiée, 0 non lue** (au lieu d’une pile anonyme sans calibration).
3. **Mission `mcp --screen`.** Nouveau processus, manageuse minimale `aller_retour.py mcp` : `open` 0,74 s, dépôt 2,26 s, reprise 2,33 s, `close` 0,68 s, tous confirmés ; mission `confirmed`. Chaque transfert est précédé de `slot_hover`, `tooltip_read`, `tooltip_confirmed` (« l’infobulle nomme minecraft:coal »), puis garde, clic et `transfer_done`. La pile de pierre, désormais identifiée par l’empreinte apprise, ne bloque pas le transfert.

Conclusion : `learn`, l’écriture de la calibration au format 1 et sa réutilisation par un nouveau processus sont qualifiés en direct pour une pile de pierre à l’échelle 4 ; la confirmation par l’infobulle est qualifiée dans les deux parcours publics (`json --screen` en 10.27, `mcp --screen` ici), ce qui requalifie 10.19 et 10.20 avec `mutating`.

### 10.29 Pile ambiguë écartée à bon droit (ID3), en direct

Essai autorisé le 2026-12-13 sur `917bfb1`, mêmes conditions que 10.27 (monde restauré avant chaque passage, échelle 4, `en_us`, `config-identification.json`, `mutating`).

- **Premier passage, sans objet :** une porte en cuivre devait fournir une pile ambiguë (même texture que les autres portes en cuivre, d’après la mesure d’ID1). En 1.20.6, les portes en cuivre relèvent de la fonctionnalité expérimentale 1.21 : la commande `/item replace` n’a rien placé (`context.observation.identity` : 1 identifiée, 0 non identifiée). La mission de charbon a été confirmée sans apporter la preuve recherchée.
- **Second passage :** 16 charbons en barre d’action et 3 champignons bruns dans l’inventaire principal. Coffre ouvert, `context.observation.identity` : **1 identifiée, 1 non identifiée (`ambiguous`), 0 non lue** — le champignon brun n’est distinguable du rouge que dans une zone neutralisée, ses candidats (champignons) excluent le charbon, et le gabarit du charbon est confirmé par la pile identifiée. Mission `aller_retour.py json` : `open` 0,81 s, dépôt 2,96 s, reprise 2,61 s, `close` 0,55 s, **tous confirmés**, mission `confirmed`. La preuve de chaque transfert exige la pile anonyme inchangée (position et quantité).

Conclusion : la règle d’ID3 qui écarte une pile non identifiée à bon droit est qualifiée en direct (pile ambiguë dont les candidats excluent l’objet demandé) ; le refus quand les candidats ne sont pas établis l’était déjà (10.23).

### 10.30 Échelle d’interface 3 par redimensionnement : lecture du coffre refusée

Essai autorisé le 2026-12-13 sur `05044fb`. L’instance a `guiScale:0` (échelle automatique) : l’opérateur a réduit la zone cliente de 2752 × 1104 à 2752 × 900 par `SetWindowPos` (processus conscient du DPI), sans modifier les options du client. Le profil lu passe à `gui_scale` 3, sans problème.

- Vue de jeu : lecture valide ; 16 charbons préparés.
- `open` (processus `json --screen` neuf) : entrée émise, résultat **`uncertain`** : la lecture du coffre ouvert est refusée, « Champs non validés (unreadable) : target_block, target_type ». Lecture seule `mc.py observe` : interface `chest` établie (63/63 cadres), charbon identifié, mais la ligne F3 du bloc visé est jugée « absente, une ligne illisible pourrait être celle-ci » : le panneau du coffre, plus large relativement à la fenêtre à l’échelle 3, recouvre une partie de la colonne droite de F3. À l’échelle 4, ces champs étaient masqués sans ambiguïté.
- Conséquence : l’ouverture reste **en attente** dans la mémoire (`screen.MinecraftIA-Qualification`). Un nouveau processus lit bien le coffre ouvert (après retour à 1104 pixels de haut, échelle 4) mais refuse toute action (« Réconcilier la requête … avant toute autre action ») et `request_reconcile` exige « une lecture fraîche d’un tick ultérieur de la même session » : le processus émetteur étant terminé, l’attente ne peut plus être levée par l’entrée publique. Échec fermé, aucune entrée supplémentaire ; Minecraft fermé coffre ouvert.

Deux écarts à traiter avant de poursuivre : (1) sous un menu, une ligne F3 recouverte par le panneau doit être publiée masquée (comme en 10.21) plutôt que de rendre toute l’observation illisible ; (2) réconcilier ou abandonner une attente laissée par un processus terminé (dette `request_reconcile`). La mesure de l’échelle 2 n’a pas été tentée.

### 10.31 Ligne F3 coupée par le panneau d’un menu : bloc visé inconnu (simulation)

Constat de 10.30 : à l’échelle 3 (fenêtre 2752 × 900), coffre ouvert, `target_block` et `target_type` étaient `unreadable` (« une ligne illisible pourrait être celle-ci ») et le moteur refusait toute l’observation alors que l’interface `chest` était établie. Qualifié **en simulation seulement** (tests de `tests/test_screen_reader.py`, `test_screen_f3.py`, `test_screen_contracts.py`) ; rien n’a été lancé dans Minecraft.

**Deux causes distinguées.**

1. *Ancrage de la colonne de droite (cause probable de 10.30, reproduite en simulation).* Le jeu aligne le texte de droite sur la largeur d’interface `ceil(largeur / échelle)`. Le balayage de F3 assombri supposait `largeur // échelle` : correct quand l’échelle divise la largeur (échelle 4 à 2752 px : 688 colonnes), faux à l’échelle 3 (2752 / 3 = 917,3 : 918 colonnes). Une ligne de droite se terminant d’un pixel de plus était jugée non ancrée, donc illisible, et la ligne du bloc visé devenait « absente avec une illisible ». L’ancre utilise désormais la largeur arrondie au-dessus (identique quand l’échelle divise la largeur). **Aucune trame réelle de l’essai n’est conservée** : la cause n’est pas vérifiée sur la capture réelle de 10.30, seulement sur une trame simulée aux mêmes dimensions.
2. *Recouvrement par le panneau (règle demandée).* Sous un menu, une ligne de F3 recouverte par le panneau reste ambiguë. Le balayage retient une ligne comme **coupée par le panneau** quand, sur une rangée qui croise le panneau : le texte touche le bord que le panneau impose à la lecture (moins d’un écart de mot), est ancré à l’autre bord de l’écran, n’est recouvert par aucune bulle et n’a aucun pixel partiel. Seule cette cause explique l’échec : toute autre ligne illisible reste comptée comme illisible.

**Règle.** Dans `assemble_f3` (lecture derrière un panneau) : ligne du bloc visé absente et ligne coupée par le panneau dans sa colonne, sans autre ligne illisible dans cette colonne ⇒ `target_block` et `target_type` **masqués** (`masked`, « ligne de F3 coupée par le panneau du menu »), sans `Problem` ; ligne du type de bloc coupée alors que la ligne du bloc est lue ⇒ les deux masqués. Autrement l’état est inchangé (`unreadable` : ligne illisible hors du panneau, ligne coupée dans l’autre colonne, ligne absente sans indice). Dans `ScreenObservation.to_engine`, **sous un menu seulement**, un couple dont un champ est `masked` (l’autre établi ou masqué) est publié inconnu (`reading.target = null`, `target_type = null`), hors des champs requis et de la provenance, comme `empty_hands` en 10.21. `unreadable`, `stale` et `inconsistent` refusent toujours ; en vue de jeu, rien ne change (un bloc visé masqué refuse).

**Pourquoi c’est sûr.**

| Opération | Lit le bloc visé ? | Effet de la règle |
| --- | --- | --- |
| `close` | non (menu de coffre, curseur vide) | inchangé |
| `transfer_exact` | non : identité du coffre ouvert (`open_chest`), curseur vide, cases lues | inchangé, voir ci-dessous |
| `open`, `sleep`, `navigate`, `target` | oui, mais exigent la vue de jeu | `screen_policy.REQUIRED` les retire tant que le champ n’est pas `ok` ; `plan` et `verify_observed` exigent déjà `screen == "jeu"` |

L’identité `open_chest` est dérivée de la visée **avant** l’ouverture (mémoire du lecteur) et recoupée avec la visée assombrie derrière le panneau (`_dim_chest_evidence` exige `target_block` et `target_type` établis dans les deux trames). Un bloc visé masqué ne confirme plus ce recoupement : la mémoire du menu est abandonnée et `open_chest` reste inconnu, donc `transfer_exact` reste retiré et un `open` ne confirme pas l’identité du coffre (« incertain »). Rien n’est relâché : seul le refus global de l’observation disparaît, et `close` redevient possible. Le champ public `reading.target` (déjà `tuple | None`) ne distingue pas « rien n’est visé » d’« inconnu » sous un menu : aucune action de menu n’en dépend, et la mémoire du monde ne note rien quand l’un des deux est `null`.

**Limites.** (a) La raison de retrait d’`open` sous un menu avec visée masquée est, dans `screen_policy`, `f3_closed` (le code des champs F3 masqués) : libellé imprécis, à revoir hors de ce lot. (b) Une ligne entièrement recouverte, sans aucun pixel de texte lisible, n’est pas distinguée : elle reste « absente derrière le panneau » (`unreadable`). (c) L’identité `open_chest` n’est restaurée que si la ligne du bloc visé est lue derrière le panneau : à l’échelle 3, c’est la correction d’ancrage (cause 1) qui peut le permettre, pas la règle de masquage.

**À qualifier en jeu.** Échelle 3 par redimensionnement (2752 × 900) : lecture du coffre ouvert sans refus ; `target_block` lu ou masqué selon la trame réelle ; `open_chest` confirmé par `json --screen open` (coffre simple, puis double) ; échelle 4 inchangée ; une ligne illisible hors du panneau refusée.

### 10.32 Réconciliation d’une attente laissée par un processus terminé (simulation)

Constat de 10.30 : un `open` resté incertain dans un processus terminé bloquait le monde de mémoire, `request_reconcile` exigeant une lecture de la même session. Décision du joueur : réconciliation entre processus par preuve de l’effet attendu, jamais par renvoi d’entrée. Qualifié **en simulation seulement** (tests de `tests/test_manager.py`) ; rien n’a été lancé dans Minecraft.

- **Règle.** Une session d’observation différente peut lever l’attente quand la lecture fraîche est fraîche (≤ 1,5 s), que la dimension lue est celle de la session, que `window`, `pid` et `hwnd` sont publiés et égaux à ceux de l’observation de référence persistée (même `integrated`), que la configuration enregistrée est inchangée et que `verify_observed` prouve l’effet attendu contre cette référence. Le monde et la dimension sont ceux de la portée de la requête (autre monde ou autre configuration de dimension : requête inconnue).
- **Effet absent ou incertain.** L’attente demeure (`Uncertain`, « l’absence d’effet ne peut pas être conclue depuis une autre session ») : un `open` suivi d’une vue de jeu ne distingue pas une entrée jamais émise d’un coffre ouvert puis refermé, et la mémoire ne note pas si une entrée a été émise avant l’arrêt du processus. Pour `transfer_exact`, la preuve exige les variations exactes des deux inventaires depuis la référence ; partiel, surplus, non appliqué ou pile non identifiée (marqueur interne non persisté) maintiennent le blocage.
- **Même session.** Inchangée : tick ultérieur exigé.
- **Correctif associé.** Les partenaires de double coffre et les centres de cases de la référence persistée, convertis en listes par JSON, sont rétablis en tuples avant la vérification (sans cela, un `open` de double coffre ne pouvait pas être relu depuis la mémoire).
- **À qualifier en jeu.** Un `open` émis par `json --screen`, processus terminé, puis un nouveau processus : levée de l’attente par `request_reconcile` sur la lecture du coffre ouvert (cas de `id3-01ebc7-open`, dépendant aussi de l’écart de lecture F3 de 10.30), puis action suivante acceptée ; contrôle du refus quand le coffre est fermé.

### 10.33 Abandon explicite d’une attente, réservé au joueur (simulation)

Constat de 10.32 : une attente dont la fenêtre a disparu reste bloquée, `request_reconcile` ne levant que l'effet prouvé présent. Décision du joueur : opération d'**abandon explicite**, réservée au joueur. Qualifié **en simulation seulement** (`tests/test_manager.py`, `tests/test_mc_abandon.py`, mémoire SQLite temporaire) ; rien n'a été lancé dans Minecraft et aucune entrée Windows n'est possible dans ce chemin.

- **Voie.** Commande d'opérateur `scripts/mc.py abandon --world … --request-id …` (ni `json` ni `mcp`, protocole v1 inchangé : `request_abandon` et `abandon` sont des opérations inconnues et aucun outil MCP ne porte ce nom). Elle affiche la requête, exige **ABANDONNER**, puis appelle `abandon_request` (verrou d'effet de la mémoire, comme une action ou une réconciliation) et journalise sous `reports/abandon-<id>.jsonl`.
- **Effet noté.** Statut additif `abandoned` dans la table `requests` (colonne texte, aucun changement de schéma ni de `user_version` ; le statut sort de l'index des requêtes non résolues) et résultat `{"status": "unknown", …}` : l'effet n'est jamais « confirmé » ni « absent ». La requête désignée et son monde sont seuls touchés ; une requête terminée est refusée ; l'abandon est idempotent ; `finish` et `request_reconcile` ne réécrivent plus une requête abandonnée ; renvoyer son identifiant rend l'enregistrement sans entrée.
- **Mission.** Suspendue tant que la dernière requête de la mission est l'abandonnée (`suspension_reason`) ; l'action suivante repart d'une observation fraîche, sous un nouvel identifiant.
- **Limite.** Un processus `json`/`mcp` resté ouvert garde son attente interne (`Engine.pending`) : il doit être relancé.
- **À qualifier en jeu.** Abandon de `id3-01ebc7-open` sur la mémoire réelle puis action suivante acceptée depuis une observation fraîche.

### 10.34 Missions aux échelles 3 et 2, en direct

Essai autorisé le 2026-12-14 sur `7a34e44` (correctif d’ancrage F3 de 10.31 inclus), Minecraft Java 1.20.6 vanilla en solo, instance FTB, `en_us`, `config-identification.json`, `mutating`. Échelle automatique (`guiScale:0`) : l’opérateur réduit la zone cliente par `SetWindowPos` après le chargement du monde, sans modifier les options ; le monde est restauré avant chaque passage. Préalable : l’attente `id3-01ebc7-open` de 10.30 a été abandonnée par `mc.py abandon` (mémoire locale sauvegardée avant).

| Zone cliente | Échelle lue | `open` | Dépôt | Reprise | `close` | Mission |
| --- | --- | --- | --- | --- | --- | --- |
| 2752 × 900 | 3 | 0,73 s | 2,08 s | 1,91 s | 0,50 s | `confirmed` |
| 2752 × 700 | 2 | 0,62 s | 1,93 s | 1,83 s | 0,44 s | `confirmed` |

À chaque échelle : première trame de preuve d’ouverture à 172 ms, charbon identifié par gabarit dans la barre et dans le coffre, chaque transfert précédé de `tooltip_confirmed` (« l’infobulle nomme minecraft:coal »), puis garde, clic et `transfer_done` ; cinq critères confirmés. Le refus de 10.30 (lecture du coffre à 2752 × 900) ne se reproduit pas : la cause d’ancrage identifiée en 10.31 est confirmée en pratique. La fenêtre a été remise à 2752 × 1104 après l’essai.

Conclusion : lecture, identification du charbon, survol, confirmation par l’infobulle et transfert sont qualifiés en direct aux échelles 2, 3 et 4 pour la mission de charbon.

### 10.35 Série 1 d’objets à l’échelle 4 : premier essai

Essai autorisé le 2026-12-14 sur `94d5105`, Minecraft Java 1.20.6 vanilla en solo, instance FTB (relancée par le joueur), `MinecraftIA-Qualification` restauré, échelle 4, `en_us`, `config-identification.json`. Préparation par l’opérateur (`/item replace`) dans l’inventaire principal, cases 27 à 38 : lingot de fer ×16, fer brut ×4, torche ×4, seau ×2, entonnoir ×2, bloc de fer ×2, planches de chêne ×4, minerai de fer ×2, four ×2, coffre ×2, lit blanc ×1, pomme dorée enchantée ×2. Captures et lecture locales sous `captures/qualification-e6/serie1/` et `id4-survol/`.

| Constat | Détail |
| --- | --- |
| Identification par gabarit | lingot de fer, fer brut, torche, seau : « gabarit unique » ; entonnoir non lu (case sous le pointeur lors de la lecture) ; blocs rendus en 3D, coffre, lit, pomme enchantée : « texel non uniforme », non identifiés, comme prévu. |
| Quantités | lues pour les piles foncées (fer brut 4, torche 4, planches 4, minerai 2…) ; **illisibles** pour le lingot de fer ×16 et le seau ×2 (« pixels de texte sans ombre ») et pour le lit ×1 (« pixels de la couleur du texte hors de la grille ») : les texels clairs de l’icône touchent la zone de quantité. |
| Survol | 11 survols sur 12 : « aucun cadre d’infobulle complet près du curseur » alors que l’infobulle est affichée (capture : « Iron Ingot ») ; le liseré semi-transparent du cadre passe au-dessus des icônes des cases voisines occupées, ce que le repérage de 10.26 (cases voisines vides) n’avait pas rencontré. Pomme enchantée : `hover_slot_changed` (reflet animé). |
| Mission `json --screen` (16 lingots de fer) | `open` confirmé ; `transfer_exact` **refusé avant toute entrée** (« capacité indisponible ») : cases non lues dans l’inventaire. |
| Fermeture | refusée par une nouvelle `screen-session` (pointeur sur les cases, capacité retirée) ; confirmée par un nouveau processus `json --screen`, qui gare d’abord le pointeur. |

Conclusion : échec fermé sur toute la ligne, aucune entrée de transfert émise. Trois limites de lecture à corriger avant de poursuivre la série 1 : (1) quantité d’une pile dont l’icône est claire ; (2) repérage du cadre d’infobulle au-dessus de cases occupées ; (3) pile unique (sans chiffre) d’un objet clair. Les échelles 3 et 2 n’ont pas été essayées pour cette série.


### 10.36 Quantité d'une pile dont l'icône est claire (simulation)

Correctif des limites (1) et (3) de 10.35 (quantité d'une icône claire ; pile sans chiffre d'un objet clair). Cause : la lecture exigeait que tout pixel de la couleur du texte de la zone de quantité ait une ombre portée, et rejetait tout pixel de cette couleur hors de la grille d'échelle. Les texels clairs d'une icône (lingot, seau, lit en rendu 3D) ont cette couleur : la case entière devenait illisible, y compris la pile sans chiffre.

**Règle retenue** (`TemplateGlyphReader.read_over_artwork`, utilisée pour les cases de menu ; la pile portée garde la lecture stricte) :

- l'**encre prouvée** est un pixel uniforme de la couleur du texte dont la cellule d'ombre portée est uniforme de la couleur de l'ombre ;
- une quantité est un texte de 1 à 3 chiffres qui se termine exactement à la colonne 18 de la case et dont toute l'empreinte (encre sur la couleur du texte, ombre sur la couleur de l'ombre) concorde avec les cellules ; toute l'encre prouvée doit se trouver dans cette empreinte ;
- les pixels clairs hors empreinte, y compris dans des cellules non uniformes, sont l'icône ;
- encre prouvée sans lecture complète (glyphe partiel, masqué ou inconnu), ou plusieurs lectures ⇒ illisible ; aucune encre prouvée ⇒ pile non annotée (`1`, `DERIVED`), sauf si la garde d'ombre (au moins 4 pixels de la couleur de l'ombre sans chiffre) subsiste ⇒ illisible.

**Pourquoi c'est sûr.** Un chiffre réel laisse toujours des pixels de la couleur du texte avec leur ombre : sa lecture est donc soit complète et ancrée, soit illisible. Un texel d'icône ne peut produire un chiffre qu'en dessinant l'empreinte complète d'un glyphe, ombre comprise, à l'emplacement exact d'un texte aligné à droite. Il ne peut pas non plus faire lire un autre chiffre : un texel clair qui emprunte l'ombre d'un glyphe voisin (cas du lingot ×16, où l'ombre du texel est sous l'encre du « 1 ») reste hors empreinte et est ignoré, alors que l'ancienne règle le comptait comme encre et échouait. Limite inchangée : un chiffre de tête entièrement recouvert, sans résidu, n'est pas détectable.

**Rejeu de la trame réelle de 10.35** (`id4-survol/d7b2e684-1-return_frame.png`, cases 27 à 38, fichier local ignoré par Git) : les douze quantités attendues sont lues, dont lingot de fer ×16 et seau ×2, auparavant illisibles, et le lit ×1 publié `1` (source `DERIVED`) ; les neuf autres sont inchangées. Test de rejeu `RealCountReplayTests`, sauté si la trame ou `config.local.json` manquent. Tests synthétiques : icône claire avec 16, 2 et sans chiffre ; texel clair adossé à l'encre ; texels isolés d'un rendu 3D ; glyphe partiel ou masqué, ombre seule, texte non ancré : illisible ; style sans ombre refusé ; pile portée toujours stricte.

**Statut.** Simulation et rejeu d'une trame réelle seulement ; aucun essai dans Minecraft. À requalifier en direct avec la série 1 (échelle 4, puis 3 et 2). Reste la limite (2) de 10.35, le repérage du cadre d'infobulle, traitée ailleurs.

### 10.37 Cadre d’infobulle au-dessus de cases occupées, en simulation

Correction du constat (2) de 10.35, sans Minecraft ni entrée : vérifiée en simulation et en rejeu passif de trames locales ignorées par Git.

- **Cause confirmée.** Dans les trames de 10.35, le liseré passe bien au-dessus des icônes voisines, mais les plages de couleur mesurées en 10.26 (cases voisines vides) étaient trop étroites. Sur le liseré bas, quelques pixels ont un bleu de 50 pour un minimum accepté de 52 ; sur le montant droit, le bas du dégradé a un bleu de 57 ou 58 pour un minimum de 59. Le repérage ne retenait alors aucun cadre. Les valeurs observées suivent le rendu vanilla : fond `0xF0100010`, puis liseré `0x50` (haut `0x505000FF`, bas `0x5028007F`, montants en dégradé), mélangés à ce que la trame montrait déjà dessous.
- **Règle.** La couleur d’un pixel de liseré ou de fond est comprise dans l’enveloppe de ce mélange : chaque canal vaut `a·liseré + (1 − a)·(0,941·fond + 0,059·dessous)` pour un dessous quelconque entre 0 et 255, avec 1,5 de marge pour les arrondis. Les montants suivent le dégradé selon la ligne, à une ligne GUI près. Cette enveloppe s’ajoute aux plages mesurées d’origine, qui restent acceptées : toute lecture de 10.26 est conservée. Rien d’autre ne change : cadre **unique** (deux candidats : ambigu), géométrie des quatre côtés cohérente avec l’échelle, fond opaque, encre et ombre exactes, avance des glyphes lue par les gabarits de police. Une couleur hors de l’enveloppe (liseré d’une autre teinte, plus opaque ou plus clair, fond transparent ou d’une autre couleur, un seul pixel étranger) refuse le cadre.
- **Tests.** Liseré mélangé sur des icônes voisines variées aux échelles 2, 3 et 4 (noms lus, cadre exact), voisines vides inchangé, cinq faux cadres refusés sur icônes, un pixel hors enveloppe refusé sur chacun de trois côtés, deux cadres mélangés ambigus. Un rejeu facultatif des trames locales est ignoré si elles sont absentes.
- **Rejeu passif.** Les deux trames de survol de 10.35 encore disponibles localement rendent `Iron Ingot` et `Bucket` (l’ancien code : aucun cadre), les six trames de 10.26 rendent toujours `Coal`, et les trames de retour ne donnent aucun nom. Un balayage de curseurs voisins ne produit que le nom attendu ou aucun nom. Les dix autres trames de 10.35 ne sont plus disponibles : la correction reste à qualifier en jeu sur la série 1.

Restent à traiter les constats (1) et (3) de 10.35 (quantités) et la qualification en jeu.

Après la vérification indépendante, l’enveloppe par ligne des montants (`_side_envelope`) est initialisée hors plage : une ligne qu’aucune ligne GUI entière ne couvre est refusée au lieu de dépendre d’une mémoire non initialisée (cas aujourd’hui exclu par la hauteur multiple de l’échelle).

### 10.38 Série 1 d’objets à l’échelle 4 : requalification

Essai autorisé le 2026-12-14 sur `da2d276` (correctifs 10.36 et 10.37), mêmes conditions que 10.35 : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré, échelle 4, `en_us`, `config-identification.json`, mêmes douze objets en cases 27 à 38.

| Étape | Résultat |
| --- | --- |
| Survol des 12 piles (`screen-session`, cadre capturé) | 11 noms lus : Iron Ingot, Raw Iron, Torch, Bucket, Hopper, Block of Iron, Oak Planks, Iron Ore, Furnace, Chest, White Bed (0,70 à 0,85 s par survol, 1,74 s pour le premier avec stationnement) ; pomme dorée enchantée refusée (`hover_slot_changed`, reflet animé). |
| Mission `json --screen`, 16 lingots, avant apprentissage | `open` confirmé ; dépôt **refusé avant toute entrée** (`item_unidentified` : 7 piles non identifiées ne peuvent pas être écartées), comportement ID3 attendu. |
| `learn` (opérateur) | bloc de fer, planches de chêne, minerai de fer, four, coffre, lit blanc appris en un essai chacun ; pomme refusée (`hover_slot_changed`). |
| Mission après apprentissage | dépôt refusé avant entrée (`item_unidentified`, 1 pile : la pomme). |
| Mission sans la pomme (retirée par l’opérateur) | `open` 0,70 s, dépôt 2,35 s, reprise 2,34 s, `close` 0,64 s ; chaque transfert précédé de `tooltip_confirmed` (« l’infobulle nomme minecraft:iron_ingot ») ; mission `confirmed`. |

Incident d’opérateur, sans effet sur l’outil : le script de retrait de la pomme rejouait le regard vers le bas de la préparation (+18,9°), et `look` de `screen-session` est relatif. Le moteur a refusé `open` (« le type du bloc visé doit être confirmé ») tant que le coffre n’était plus visé ; une lecture sur le ciel a donné `observation_blocked`. Le regard a été ramené par l’opérateur (tangage 19,6°, coffre visé) avant la mission confirmée.

Conclusion : à l’échelle 4, les quantités des icônes claires et les infobulles au-dessus de cases occupées sont qualifiées en direct ; ID3 refuse un transfert tant qu’une pile non identifiée subsiste, et `learn` lève ce refus pour les objets non animés. Restent : piles à reflet animé (aucun apprentissage possible par survol), échelles 3 et 2 de la série.

### 10.39 Série 1 d’objets aux échelles 3 et 2

Essai autorisé le 2026-12-14 sur `79de26b`, mêmes conditions que 10.38, la zone cliente étant réduite par l’opérateur (`SetWindowPos`, options inchangées) après le chargement du monde ; monde restauré avant chaque échelle, fenêtre remise à 2752 × 1104 à la fin. Script d’opérateur local : `captures/qualification-e6/operateur/serie_echelle.sh`.

| Zone cliente | Échelle lue | Survols lus | `learn` | `open` | Dépôt | Reprise | `close` | Mission |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2752 × 900 | 3 | 11 sur 12 (0,62 à 0,69 s ; 1,46 s le premier) | 6 objets en 3D | 0,67 s | 2,14 s | 1,99 s | 0,54 s | `confirmed` |
| 2752 × 700 | 2 | 11 sur 12 (0,51 à 0,61 s ; 1,24 s le premier) | 6 objets en 3D | 0,58 s | 1,97 s | 1,86 s | 0,48 s | `confirmed` |

À chaque échelle, mêmes noms lus qu’en 10.38, pomme enchantée refusée au survol et à l’apprentissage (`hover_slot_changed`) puis retirée par l’opérateur avant la mission ; chaque transfert de 16 lingots précédé de `tooltip_confirmed`. Les empreintes apprises sont propres à chaque échelle (fichier de calibration par échelle).

Conclusion : la série 1 (hors piles à reflet animé) est qualifiée en direct aux échelles 2, 3 et 4 en vanilla 1.20.6 solo, `en_us`.

### 10.40 Pile à reflet d’enchantement animé écartée comme candidate (simulation et rejeu local)

Résultat en **simulation et rejeu passif** de trames locales (aucune entrée, pas de Minecraft, pas de réseau) ; rien de nouveau n’est qualifié en direct.

**Constat de départ (10.38, 10.39).** La pomme dorée enchantée (reflet animé) restait non identifiée, sans candidats lus (`candidates` absent, la case étant « non uniforme »), donc bloquait par ID3 le transfert de tout autre objet (`iron_ingot`) tant qu’elle était dans le menu.

**Hypothèse vérifiée sur les trames réelles** (séries 10.35, 10.38 et 10.39, échelles 4, 3 et 2 ; case 38 lue sur 21 des 24 trames par échelle, les 3 autres étant sous le curseur ou l’infobulle, donc non vérifiées par la grille de cadres) :

| Mesure (identique aux trois échelles, sauf mention) | Résultat |
| --- | --- |
| Silhouette (texels qui s’écartent du fond exact, hors zones de quantité et de durabilité) | une seule silhouette sur les 21 phases de chaque échelle, égale au masque non transparent du gabarit de `golden_apple` (même texture pour `enchanted_golden_apple`) |
| Fond de case | texels transparents du gabarit toujours au fond exact `(139, 139, 139)` |
| Texels non uniformes | 47 à 52 sur environ 52 visibles : le reflet varie à l’intérieur de chaque texel opaque |
| Plus sombre que la texture | jamais de plus de 3 niveaux sous la texture de base (4 à 10 texels sur 1092 à −3 par échelle), jamais de dépassement de silhouette |
| Écart au lingot de fer | 55 texels incompatibles au moins par trame (3 de silhouette, 52 de couleur, marge de 12) ; 0 pour la pomme |
| Vignette de la case | 9 vignettes différentes sur 9 lectures : le pixel-hash varie d’une trame à l’autre |

L’hypothèse tient : la silhouette est stable, le fond reste net, aucun dépassement.

**Règle retenue.** `TemplateIconReader.explain` rend le nouvel état `animated` (`MatchStatus.ANIMATED`) quand une icône a des texels non uniformes (au moins 8, au moins la moitié des texels qui s’écartent du fond), au moins 8 texels de fond exact (le fond est donc bien celui attendu : pas de voile de survol) et un **gabarit témoin** (même silhouette exactement, aucune incompatibilité). Un gabarit est alors **écarté** des candidats quand au moins 4 texels (hors zones neutralisées) lui sont incompatibles : texel observé hors de sa silhouette (gabarit transparent, observation hors du fond exact), ou texel opaque du gabarit dont un pixel observé est plus sombre que la texture de plus de 12 niveaux (le rendu en donne 3 au plus ; un reflet additif ne peut qu’éclaircir). Les texels semi-transparents ne comptent pas. Les autres gabarits sont les candidats de la pile, qui reste **non identifiée** (`Field` inconnu, `UNREADABLE`, motif `unknown`) même si une empreinte apprise est d’accord ; sans témoin (recouvrement, silhouette 3D, fond de survol, quelques pixels isolés), l’état reste « illisible » sans candidats, donc la pile continue de bloquer. La condition d’ID3 sur le gabarit de l’objet visé, confirmé par une pile identifiée, est inchangée.

**Pourquoi c’est sûr.** Le moteur n’écarte la pile que s’il prouve que l’objet visé ne peut pas produire ce rendu : une pile de cet objet est la silhouette de son gabarit plus, au plus, un calque additif sur ses texels opaques. Le doute (silhouette partielle, fond inconnu, curseur ou pile portée, quantité illisible, texel opaque dont la couleur propre est déjà sous le fond) ne retire aucun candidat. Un gabarit de même silhouette et de couleurs voisines (écart sous la marge) reste candidat. La pile portée (`held`, fond inconnu) n’utilise pas cette logique.

**Rejeu des trames locales** (`RealGlintReplayTests`, `skipUnless`), lecteur de gabarits sur le jar 1.20.6 : à chaque échelle (4, 3, 2), case 38 non identifiée sur toutes les trames lues (21), `iron_ingot` hors des candidats, `golden_apple` dedans (18 à 20 candidats, surtout des vitres teintées de faible opacité) ; les 3 trames où la case est sous l’infobulle ou le curseur restent sans candidats. Au niveau du moteur, sur les 12 trames « curseur garé » de chaque échelle : la pomme n’est plus parmi les piles qui pourraient être le lingot, les six blocs 3D non appris restent bloquants (non uniformes sans témoin), et la pomme reste bloquante pour `golden_apple`.

**Preuve d'effet avec une pile animée (extension, simulation et rejeu local).** Lever `item_unidentified` ne suffisait pas : `verify_transfer` comparait les vignettes des autres cases, et celle de la pomme changeait à chaque lecture (9 sur 9 différentes). Désormais la preuve de lecture d'une pile animée porte `animated:<signature>`, signature de sa silhouette (hachage des texels qui s'écartent du fond, indépendant de l'échelle), et `screen_actions.slot_contents` la compare par **quantité, silhouette et état animé** au lieu de la vignette. Toute autre différence reste une contradiction (`other_state`, suspension, aucun renvoi) : quantité, silhouette, disparition, apparition, passage animé ↔ non animé, et arrivée dans la pile animée (case de destination changée autrement que par l'arrivée de la pile). Une pile animée n'est jamais source : `prepare_transfer` et `prepare_stack` (prise) la refusent avant toute entrée (`stack_precondition`) ; une destination animée n'est pas connue avant le clic (le jeu choisit la case), elle est donc couverte par la preuve : tout changement de cette case est une contradiction. La signature est la seule preuve de l'identité de la pile entre deux lectures (elle ne dit rien de son objet) : une pile remplacée par une autre de même quantité et de même silhouette ne se distingue pas, ce qui n'arrive pas à un Maj + clic sur une autre case.

Rejeu local : à chaque échelle, les 21 phases lisibles de la case 38 donnent un seul contenu (`(None, 2, animated:…)`) et plus de dix vignettes différentes. Reprise après redémarrage (`verify_persisted_effect`) : inchangée et fermée. L'observation stockée est publique, donc sans le marqueur interne ; le groupe contenant une pile non identifiée, animée ou non, est inconnu, et `verify_observed` lève `Uncertain` (testé) : l'effet reste non prouvé, jamais conclu, jamais renvoyé.

Reste à qualifier en direct : le transfert de 16 lingots avec la pomme enchantée dans le menu, sans la retirer.

### 10.41 Pile à reflet animé laissée dans le menu, en direct

Essai du 2026-12-14 sur `15d5dab` (10.40), dans le cadre de l’autorisation d’autonomie donnée par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, `MinecraftIA-Qualification` restauré avant chaque échelle, `en_us`, `config-identification.json`, mêmes douze objets qu’en 10.38, **pomme dorée enchantée laissée en case 38**. Les empreintes apprises la veille (10.38, 10.39) sont réutilisées : `learn` ne trouve plus que la pomme, refusée (`hover_slot_changed`).

| Zone cliente | Échelle | `open` | Dépôt | Reprise | `close` | Mission |
| --- | --- | --- | --- | --- | --- | --- |
| 2752 × 1104 | 4 | 0,78 s | 3,13 s | 3,37 s | 0,69 s | `confirmed` |
| 2752 × 900 | 3 | 0,66 s | 2,96 s | 3,04 s | 0,58 s | `confirmed` |
| 2752 × 700 | 2 | 0,64 s | 2,70 s | 2,73 s | 0,64 s | `confirmed` |

À chaque échelle : pas de refus `item_unidentified` (la pomme est écartée comme lingot par sa silhouette), transfert précédé de `tooltip_confirmed`, `transfer_done` malgré la vignette changeante de la pomme. Chaque transfert comporte un stationnement supplémentaire après le clic (« cases inconnues sous le curseur »), d’où environ 0,8 s de plus qu’en 10.38 et 10.39.

Conclusion : une pile à reflet animé ne bloque plus le transfert d’un autre objet, aux échelles 2, 3 et 4 ; elle reste non identifiée et n’est jamais source d’un transfert.

### 10.42 `screen-session` : stationnement avant la lecture d’`open` et `close` (simulation)

**Constat (10.35).** Une nouvelle `screen-session` armée refusait `close` (`refused`, `precondition`, « Capacité indisponible dans cette session. ») sur un coffre ouvert par un autre processus, pointeur au-dessus des cases, alors que `json --screen` le fermait après avoir garé le pointeur. **Cause.** `screen_session` lisait par `Engine.observe` avec `ScreenControl.auto_park` à son défaut (faux) : seul `serve_screen` l’activait. Le stationnement de `observe_idle` n’avait donc pas lieu, des cases restaient cachées sous le curseur et la capacité `close` était retirée du catalogue de la lecture. **Correction.** Pour les seules commandes `open` et `close`, `screen_session` lève `auto_park` pendant la lecture qui précède `Engine.propose`, puis le rétablit. C’est le même code que le chemin `json --screen` (`observe_idle`, `maintain_once(only="park")`, preuve du stationnement), sans nouvelle entrée : un seul déplacement gardé, aucun bouton, journalisé `auto_park_before_read`. Un pointeur déjà garé ne déclenche aucun stationnement ; un stationnement refusé ou non prouvé laisse `close` refusé sans autre entrée ; l’arrêt d’urgence et le focus (`--focus`) sont inchangés. `observe`, `status` et les autres commandes ne stationnent pas. **Qualification :** simulation seulement (`tests/test_mc_screen_session.py`, `TestFreshSessionOnAnOpenChest`).

### 10.43 Lot E6.5 : Maj + clic vers des piles partielles identiques (simulation)

Le transfert d’une pile identifiée modélise désormais la règle de Minecraft (`quickMoveStack` du coffre) et prouve l’arrivée contre cette prédiction. La pile remplit d’abord les piles identiques non pleines de l’autre inventaire, dans l’ordre des cases (inversé vers l’inventaire du joueur, croissant vers le coffre), puis la première case vide reçoit tout le reste ; sans case vide, le reste demeure dans la source. La taille maximale de pile n’est jamais devinée : sans valeur fiable (`stack_limit`, aucune source dans le code), une pile identique n’est acceptée que si la pile entière y tient avec certitude (la quantité d’une pile du même objet vue dans le menu en minore la taille) ; sinon le transfert est refusé avant toute entrée (`stack_precondition`). Sont aussi refusés avant entrée : une case de destination non lue avant l’arrivée prédite, une pile non identifiée ou animée qui pourrait être l’objet (`item_unidentified`, règle ID3 inchangée) et une destination où rien ne peut arriver (`destination_full`). Après le clic, `verify_transfer` exige la somme exacte, que seules les cases prédites changent et que la source soit vidée ou réduite du reste prédit ; une somme fausse donne `transfer_mismatch`, une autre répartition, case ou objet donne `other_state`, une source réduite autrement donne `transfer_partial`, tous en suspension sans renvoi. Conséquence : l’arrivée n’est plus acceptée dans n’importe quelle case vide, seule la première case vide dans l’ordre de Minecraft est prédite. La source anonyme garde son chemin (case vide exigée, fusion non prouvable). Risque résiduel : les piles sont comparées par identifiant seul ; des composants différents (nom, enchantement) empêchant une fusion seraient rattrapés après le clic en `other_state`. Résultats en simulation seulement.

### 10.44 Fermeture par `screen-session` neuve et fusion E6.5, en direct

Essais du 2026-12-14 sur `d5db688` (10.42, 10.43), reprise autonome autorisée par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, `MinecraftIA-Qualification` restauré avant chaque essai, échelle 4, `en_us`, `config-identification.json`.

| Essai | Résultat |
| --- | --- |
| Mission habituelle (16 lingots, série 1, pomme enchantée laissée) sous la règle d’arrivée prédite | `open` 0,79 s, dépôt 3,35 s, reprise 3,11 s, `close` 0,76 s ; chaque `transfer_done` porte « arrivée exactement celle prédite » ; mission `confirmed`. La reprise arrive bien dans la case prédite par l’ordre inversé vers le joueur. |
| `open` par une `screen-session`, puis `close` par une **nouvelle** `screen-session`, pointeur resté sur les cases | La nouvelle session journalise `auto_park_before_read`, gare le pointeur (un déplacement prouvé), puis `close` est `confirmed`. Le refus de 10.35 ne se reproduit pas. |
| Fusion : coffre case 0 avec 8 lingots, joueur 16 lingots (case 27) et 32 lingots (case 28), mission `json` de dépôt de 16 lingots | Dépôt accepté (24 ≤ 32 lingots vus : la pile tient avec certitude), `tooltip_confirmed`, clic, puis `transfer_done` : « arrivée exactement celle prédite dans la destination (pile identique), autres cases inchangées » ; `open` 0,79 s, dépôt 2,29 s, `close` 0,56 s ; mission `confirmed`. |

Conclusion : la fermeture par une session neuve et la fusion d’une pile identifiée dans une pile partielle identique sont qualifiées en direct à l’échelle 4. Restent à qualifier : répartition sur plusieurs piles, destination sans case vide (exigent une taille maximale de pile fiable, non disponible), échelles 3 et 2 pour ces deux cas.

### 10.45 Fausse identification d’une potion lue `glass_bottle` (simulation et rejeu)

Constat en jeu (journal du 2026-12-14, Minecraft Java 1.20.6 vanilla en solo, échelle 4) : une potion de rapidité était lue `minecraft:glass_bottle`, qualité ok, « gabarit unique (case) ». Sur la trame, le contour de la bouteille correspond au gabarit à 3 niveaux près, mais le liquide teinté occupe la zone de quantité d’`IconGeometry`, que la comparaison neutralisait : 32 texels s’écartaient du gabarit de 100 à 119 niveaux sans être comptés. La comparaison n’excuse plus ces zones : un texel qui s’écarte du gabarit n’y est admis que s’il a la couleur d’un chiffre (blanc ou ombre 63, 63, 63) ou d’une barre de durabilité (noir ou couleur pleine à bleu nul), à la tolérance près. Une case n’est donc identifiée à un gabarit que si tous ses texels sont expliqués par lui ; une couche teintée inconnue n’est jamais identifiée au gabarit d’une autre couche. Rejeu : potion inconnue sans candidat, lingot voisin toujours identifié, rejeux de la pomme animée inchangés ; champignons brun et rouge désormais distingués. Limite : une pile portée (fond inconnu) ne voit pas une couche teintée qui ne couvre que des texels transparents du gabarit. Simulation et rejeu seulement.

### 10.46 Infobulles colorées ou à plusieurs lignes, retour du pointeur après un survol refusé (simulation et rejeu)

Constats de la même capture : nom aqua « Golden Apple » illisible (« couleur non reconnue ») ; infobulle de quatre lignes (flèche de rapidité) qui recouvre le menu, refuse le survol (`hover_menu_changed`) puis laisse le pointeur sur la case, ce qui bloquait les survols suivants et un `json --screen` neuf.
- **Nom coloré.** `TOOLTIP_COLORS` couvre les 15 couleurs de formatage vanilla, noir exclu : encre 0, 85, 170, 255 par canal rendue 0, 84, 168, 252, ombre (encre >> 2) rendue 0, 21, 41, 62 (mesuré sur le blanc, l’aqua, le bleu et le violet foncé). Plages exactes, sauf le blanc qui garde ses plages de 10.26. La première ligne doit être lue entièrement dans une seule couleur avec son ombre exacte ; sinon illisible.
- **Plusieurs lignes.** `_tooltip_frame_rows` reconnaît le cadre entier (zone de texte de `(L + 1) · n + 1` lignes GUI pour n ≥ 2 lignes, L = 9), liserés revérifiés sur toute la hauteur ; seule la première ligne est lue, l’interligne sous le titre doit être du fond ; hauteur inattendue, cadre incomplet ou ambigu refusés.
- **Retour du pointeur.** Le déplacement de retour (`ClickSequencer.leave`) reste permis quand le menu n’est plus établi sur la trame de garde, si la fenêtre est la même, le curseur visible encore sur la case survolée, l’interface lue comme le menu attendu ou `UNKNOWN` (cas d’une infobulle qui masque le menu ; monde, pause ou autre menu reconnus refusent le retour) et un cadre d’infobulle visible près du curseur (`has_tooltip_frame`) ; un seul déplacement, ni bouton ni touche, stationnement prouvé comme avant. Le survol lui-même exige toujours le menu établi : une infobulle qui masque le menu reste refusée.
- **Rejeu.** « Golden Apple » et « Arrow of Swiftness » lus sur les trames locales ; trames de 10.26 et 10.37 inchangées. Simulation et rejeu seulement.

### 10.47 Potion, pomme dorée et flèche, en direct

Essai du 2026-12-14 sur `00814c4` (10.45, 10.46), reprise autonome autorisée par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré, échelle 4, `en_us`. Cases 27 à 30 : pomme dorée ×4, flèche de rapidité ×4, potion de rapidité ×1, lingot de fer ×16.

| Étape | Résultat |
| --- | --- |
| Lecture seule, coffre ouvert | potion : « aucun gabarit ne correspond » (plus `glass_bottle`) ; pomme dorée : `identity_ambiguous` (pomme dorée ou enchantée) ; flèche : non identifiée ; lingot : « gabarit unique ». |
| Survols 27, 28, 29, 30, 27 | « Golden Apple » lu (nom aqua), deux fois ; flèche et potion : `hover_menu_changed` (grande infobulle qui masque le menu), **pointeur regaré** : les survols suivants réussissent (« Iron Ingot ») et `close` est confirmé dans la même session. |

Conclusion : la fausse identification de la potion ne se reproduit pas, un nom coloré se lit, et un survol refusé ne bloque plus la session. Une infobulle qui masque le menu fait toujours refuser le survol (garde inchangée).

### 10.48 Fusion E6.5 et infobulles colorées aux échelles 3 et 2, en direct

Essai du 2026-12-14 sur `9e80587`, reprise autonome autorisée par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré avant chaque essai, `en_us`, échelle automatique (hauteur client 900 puis 700, fenêtre remise à 1104 après l’essai).

| Échelle | Fusion (16 lingots vers une pile de 8 du coffre) | Survols 27, 28, 29, 30, 27 |
| --- | --- | --- |
| 3 | `open`, `transfer_exact`, `close` confirmés ; arrivée prédite (pile identique) | « Golden Apple », refus `hover_menu_changed` (flèche, potion) avec pointeur regaré, « Iron Ingot », « Golden Apple » ; `close` confirmé |
| 2 | idem | idem |

Conclusion : 10.43 et 10.46 sont qualifiés aux échelles 4, 3 et 2.

### 10.49 Pile portée : couche ajoutée dans un contour fermé (simulation et rejeu)

Suite de la limite de 10.45 : la pile portée par le curseur (fond inconnu) ne compare que les texels opaques du gabarit, donc une couche qui ne recouvre que des texels non opaques du gabarit lui échappait. Mesure sur le jar 1.20.6 (623 gabarits, 606 identifiables en pile portée) : seule paire concernée, `glass_bottle` contre `potion` (mêmes 42 texels opaques ; le liquide ajoute 32 texels, tous dans l’intérieur enclos de la bouteille) ; une potion portée pouvait être lue `glass_bottle`. `tipped_arrow`, les potions lancées et persistantes et les autres objets multicouches ne forment aucune paire. Règle : `TemplateSet.hollow()` compte les texels non opaques enclos (sans chemin par les côtés jusqu’au bord de l’icône) ; pour la pile portée, un candidat unique qui en a n’est plus rendu (`insufficient`, « contour fermé »). Conséquence voulue (« jamais presque ») : 103 des 606 gabarits (bouteille vide, portes, rails, échelles, vitres, toiles) ne sont plus identifiés en pile portée ; 503 le restent (charbon, lingots, pomme dorée, flèche, torche). La case d’inventaire (fond connu) est inchangée et aucune identification n’est ajoutée. Une empreinte apprise (S4) peut encore identifier une pile portée de statut `insufficient` : c’est voulu, car elle compare tous les pixels de l’icône, fond compris (empreinte exacte), et une potion ne peut donc pas reprendre l’empreinte d’une bouteille. Limite : une couche hors de tout contour fermé resterait invisible ; aucune paire de ce type sur 1.20.6, à qualifier pour un pack ou un mod. Simulation et rejeu seulement.

### 10.50 Nom d’une infobulle qui masque le menu, garde encadrée du survol (simulation et rejeu)

Constat de 10.47 : l’infobulle de plusieurs lignes de la flèche et de la potion de rapidité recouvre le menu ; la trame de survol ne l’établit plus et le survol était refusé (`hover_menu_changed`). Décision du joueur du 2026-12-14 : assouplir de façon encadrée. `ClickSequencer.hover` accepte le nom lu sur la trame de survol seulement si toutes ces conditions tiennent :
- le menu attendu était établi sur la trame garée prise juste avant le déplacement (garde de l’aller inchangée) ;
- même fenêtre (identité, dpi, premier plan, non minimisée) ;
- curseur visible sur la case survolée ;
- interface lue comme `UNKNOWN`, ou comme le menu attendu avec la même empreinte et les mêmes centres de cases ; jamais monde, pause ou autre menu ;
- un cadre d’infobulle unique, entièrement vérifié, dont le nom se lit par les règles de 10.46 ;
- après le retour du pointeur, la lecture garée distincte montre le menu inchangé (empreinte, contexte, centres, vignette de la case survolée) ; sinon le nom est rejeté, `hover_slot` rend `refused / hover_not_parked` et la session est suspendue comme avant.

Aucune autre entrée : un déplacement aller et un retour, ni clic ni touche. `learn` et la confirmation `mutating` ne reçoivent un nom qu’après cette preuve ; le journal consigne `covered_menu_rechecked`. Rejeu : la trame survolée réelle de la flèche (échelle 4, interface `UNKNOWN`) rend « Arrow of Swiftness ». Limite : une infobulle repliée qui couvrirait la case survolée fait refuser le nom (sûr).

### 10.51 Table vanilla des tailles maximales de pile (E6.5, simulation)

La taille maximale de pile vient d’une table écrite à la main et relue, par version du jeu (`src/minecraftia/stack_sizes.py`, 1.20.6), car cette valeur est dans le code du jeu et non dans ses données (décision du joueur du 2026-12-14). Seuls les identifiants listés sont couverts : tailles 1 et 16 par listes explicites, 64 par liste fermée ; un objet ou une version absents ne sont pas couverts. Une valeur n’est utilisée qu’après qualification en jeu : `stack_limit(item, version)` ne la rend que si elle est dans la table et dans `QUALIFIED` avec la même valeur, sinon `None`, et le transfert garde la règle de 10.43. `ScreenControl` passe à `prepare_transfer(..., version=...)` la version du profil du client ; une limite explicite l’emporte, et une valeur inférieure à une pile lue du même objet refuse avant entrée. Qualification d’une valeur : en monde de qualification, obtenir une pile pleine, vérifier qu’elle ne reçoit rien de plus (un objet de plus va dans une autre case), lire sa quantité, confirmer par `confirms_table`, puis ajouter l’entrée à `QUALIFIED` avec sa provenance (version, échelle, date, preuve).

### 10.52 Garde encadrée du survol, tailles de pile et répartition, en direct

Essais du 2026-12-14 sur `9ea5e18`, autorisés par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré avant chaque essai, `en_us`, échelle automatique.

| Essai | Résultat |
| --- | --- |
| Survols 27 à 30 puis 27 (pomme dorée, flèche de rapidité, potion de rapidité, lingot), échelles 4, 3 et 2 | « Golden Apple », « Arrow of Swiftness », « Potion of Swiftness », « Iron Ingot » lus aux trois échelles ; les infobulles de la flèche et de la potion masquent le menu, le nom est rendu après revérification du menu au retour (10.50) ; `close` confirmé. |
| Tailles de pile, échelle 4 | Piles pleines posées par commande d’opérateur puis un objet de plus donné par `/give` : lingot de fer, charbon, torche 64 ; perle de l’Ender, seau, boule de neige 16 ; seau d’eau 1. Chaque pile pleine est lue à cette quantité et l’objet de plus arrive dans une autre case (barre d’action). Les sept valeurs sont ajoutées à `QUALIFIED` (`stack_sizes.py`). |
| Répartition E6.5, échelle 4 | Dépôt de 16 lingots vers un coffre contenant une pile de 56 : `open`, `transfer_exact`, `close` confirmés, mission vérifiée ; « arrivée exactement celle prédite dans la destination (case vide et pile identique) », soit 8 sur la pile, 8 dans la première case vide. Sans la taille qualifiée, la règle de 10.43 aurait refusé avant toute entrée. |

Note d’opérateur : une case sélectionnée de la barre d’action qui tient un objet rend `empty_hands` non établi et fait refuser `open` ; l’opérateur a sélectionné une case vide (molette) avant d’ouvrir.

### 10.53 Destination sans case vide, et répartition aux échelles 3 et 2, en direct

Essais du 2026-12-14, autorisés par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré avant chaque essai, `en_us`.

- **Coffre plein de pierre taillée** (échelle 4) : 26 piles de `cobblestone` (bloc rendu en 3D, non identifié) et une pile de 56 lingots. Les deux dépôts sont refusés avant toute entrée (`item_unidentified` : les 26 piles non identifiées pourraient être l’objet déplacé, règle ID3). Comportement sûr attendu.
- **Coffre plein de charbon, avant correctif** (échelle 4, `ca52eb0`) : 26 piles de 64 charbons et une pile de 56 lingots ; dépôt de 16 lingots. La taille qualifiée (64) prédisait 8 sur la pile et un reste de 8 dans la source, mais le clic a été envoyé : l’effet constaté était exactement celui prédit, et l’action a été rendue `uncertain` (le transfert n’était pas exact), mission suspendue. **Défaut corrigé** : `ScreenControl._stack` refuse désormais un `transfer_exact` dont la prévision laisse un reste dans la source (`destination_full`, « Seuls 8 sur 16 entreraient dans l’autre inventaire : aucun clic. »), avant toute entrée ; test `test_a_predicted_remainder_refuses_the_exact_transfer_without_any_input`. La requête restée en attente a été abandonnée par `mc.py abandon` sur décision du joueur (le monde avait été restauré, l’effet n’était plus prouvable ; effet réel connu : 8 déposés, 8 restés).
- **Coffre plein de charbon, après correctif** (échelle 4) : dépôt de 16 refusé avant tout clic (`destination_full`, « Seuls 8 sur 16… ») ; dépôt de 8 confirmé (« arrivée exactement celle prédite dans la destination (pile identique) »), `close` confirmé, mission vérifiée.
- **Répartition** (16 lingots vers une pile de 56), échelles 3 et 2 : `open`, `transfer_exact`, `close` confirmés, arrivée prédite « case vide et pile identique ».

Conclusion : E6.5 (fusion, répartition, destination sans case vide) est qualifié aux échelles 4, 3 et 2 pour les objets dont la taille est qualifiée.

### 10.54 Identification par survol en cours de mission, paresseuse et bornée (ID4, simulation)

Décision du joueur du 2026-12-14. Avec `json --screen` et `mcp --screen`, un `transfer_exact` du catalogue refusé `item_unidentified` (règle ID3) déclenche, **une fois par appel**, l’apprentissage par survol des seules piles bloquantes : `LearningEngine` enveloppe `Engine.propose`, `ScreenControl.learn_for_transfer` désigne les cases (`anonymous_blockers`, à défaut les piles non identifiées que les gabarits n’excluent pas) puis appelle `learn_by_hover`. Conditions : refus avant toute entrée, aucun effet en attente, ni suspension ni clic sans preuve, menu de coffre lu ouvert, mode d’identité `auto` ou `hover`, `max_hover_per_read` ≥ 1 et budget de mission ≥ 1. Même circuit que tout survol (gardes 10.24 à 10.27, garde encadrée 10.50, arrêt d’urgence, focus), jamais de clic, empreinte adoptée seulement après preuve avant/après identique, chaque survol journalisé (`mission:<objet>`). Si au moins un survol a été tenté, **une** nouvelle décision est prise sur une lecture neuve. Une pile qui reste non identifiée garde le refus, dont la raison se termine par le motif d’apprentissage ; le résultat porte la clé additive `learning` (`status`, `reason`, `attempts`, `learned`, `budget_left`, `item`), protocole v1 inchangé. Une empreinte déjà tentée n’est pas survolée de nouveau pendant la mission. Budget `identity.max_hover_per_mission` (0 à 64, 12 par défaut, 0 désactive), réarmé à chaque `mission_create` réussi d’une mission **nouvelle**, jamais entre deux actions d’une même mission ni par une création rejouée à l’identique (sinon une manageuse pourrait contourner la borne). Précondition : identification par gabarits active (sinon une pile inconnue retire `transfer_exact` du catalogue). Simulation seulement (`tests/test_mission_learning.py`).

### 10.55 Identification par survol en mission, en direct

Essais du 2026-12-14 sur `e227b1b`, autorisés par le joueur : Minecraft Java 1.20.6 vanilla en solo, instance FTB, monde restauré avant chaque essai, `en_us`, mission `json --screen`. Coffre : 26 piles de `cobblestone` (bloc rendu en 3D, sans gabarit ni empreinte apprise au départ) et une pile de 56 lingots ; inventaire : 8 et 16 lingots. Étapes : `open`, dépôt de 16, dépôt de 8, `close`.

| Échelle | Dépôt de 16 | Dépôt de 8 | Mission |
| --- | --- | --- | --- |
| 4 | `item_unidentified` levé par **un** survol (`learning` : case 1 apprise `minecraft:cobblestone`, budget restant 11), puis nouvelle décision : `destination_full` (« Seuls 8 sur 16… »), aucun clic | confirmé | confirmée |
| 3 | idem (un survol, empreinte apprise à cette échelle) | confirmé | confirmée |
| 2 | idem | confirmé | confirmée |
| 4, nouvel essai | aucun survol : empreinte apprise réutilisée (décision en 0,9 s contre 2,6 s) ; `destination_full` | confirmé | confirmée |

Conclusion : 10.54 est qualifié aux échelles 4, 3 et 2. Une seule pile survolée suffit pour toutes les piles d’empreinte identique ; l’empreinte apprise est conservée dans le dossier de calibration (hors Git) et réutilisée par les missions suivantes.

### 10.56 Client moddé Forge 1.20.1, en direct

Essai du 2026-12-14, autorisé par le joueur : instance FTB « Minecraft 1.20.1 » composée par le joueur (Forge 47.4.16, Create 6.0.8, Create Crafts & Additions 1.3.3, Mekanism et Mekanism Generators 10.4.16.80), solo, monde `MinecraftIA-Qualification-Mods` restauré avant l’essai ([monde moddé](monde-qualification.md#monde-de-qualification-moddé)), `en_us`, échelle 4. Configuration réduite à `instance_dir` et `loader` : jar, police, langue, version et noms des mods détectés.

| Étape | Résultat |
| --- | --- |
| Version non déclarée | **Défaut corrigé** : la version détectée (1.20.1) n’atteignait pas le profil du client, F3 restait coupé (`unknown_format`). Elle est désormais reprise des métadonnées d’instance (`build_screen_observer`, test `test_an_undeclared_version_comes_from_the_instance_metadata_and_reaches_the_profile`). |
| F3 de Forge 1.20.1 | Position, lacet, tangage, dimension et immobilité lus ; bloc visé et type (`chest`) lus coffre en vue ; observation acceptée et catalogue complet. |
| Regard au loin | **Écart de version** : F3 1.20.1 affiche le bloc visé jusqu’à environ 20 blocs, au-delà de la portée de 6 mesurée sur 1.20.6 ; lecture déclarée incohérente et `look` bloqué (`observation_blocked`) sans entrée émise. Contourné par l’opérateur (regard baissé à la souris) ; corrigé en 10.57. |
| `open` | Confirmé, titre `Chest` lu. |
| `hover` 0 à 5 | Six noms lus : `Osmium Ingot`, `Andesite Alloy`, `Capacitor`, `Infused Alloy` (en jaune), `Cogwheel` (bloc en 3D), `Iron Ingot`. |
| `learn` (deux appels, 4 survols au plus par appel) | `mekanism:ingot_osmium`, `create:andesite_alloy`, `createaddition:capacitor`, `mekanism:alloy_infused`, `create:cogwheel` appris par leurs noms lus dans les jars des mods ; relecture : les six piles identifiées avec leur quantité (le fer par gabarit vanilla). |
| `close`, fermeture du jeu, restauration | Confirmés ; monde restauré identique à la référence. |

Restent à qualifier sur ce client : tailles de pile 1.20.1 (sans elles, `transfer_exact` est refusé), échelles 3 et 2, mission de bout en bout.

### 10.57 Portée du bloc visé en F3, en direct

Correctif de l’écart relevé en 10.56 : la portée maximale du recoupement entre bloc visé, position et regard (`F3Checks.target_max_distance`) passe de 6,0 à `F3_TARGET_RANGE` = 20,0 blocs. F3 affiche le bloc rencontré par son propre rayon, plus long que la portée d’interaction : celle-ci (4,5) reste vérifiée à part avant toute action sur un bloc. Le rayon du regard doit toujours traverser le bloc ; au-delà de 20 blocs, la lecture reste incohérente.

Essai du 2026-12-14, autorisé par le joueur, même instance Forge 1.20.1, même monde restauré, sans coffre posé, échelle 4.

| Étape | Résultat |
| --- | --- |
| `look 0 5`, `look 0 15` | Alignés, 3 puis 9 impulsions, chacune prouvée par F3 ; aucune lecture incohérente (auparavant bloquées). |
| `look 0 35` | 12 impulsions prouvées, arrêt à la limite d’impulsions par commande (`max_impulses`), tangage 46,4°. |
| Retour vers l’horizon (`look 0 -40`, puis `look 0 -18`) | Observation acceptée à chaque fois ; bloc visé lu à environ 3,4 puis 14,1 blocs de l’œil, recoupé avec la position et le regard. |
| Fermeture, restauration | Jeu fermé, monde restauré identique à la référence. |

Simulation : `test_screen_f3` couvre le cas mesuré (bloc à ~17,6 blocs accepté, refusé avec l’ancienne portée de 6,0) et un bloc au-delà de 20 blocs, refusé. La portée exacte de F3 n’est pas mesurée sur 1.20.6 ; 20 blocs reste une borne constatée en 1.20.1.

Pendant l’essai, le joueur a déclenché l’arrêt F8 : toutes les entrées et quatre tests du protocole ont été refusés (`stopped`) jusqu’à ce qu’il autorise la levée (`mc.py reset-stop`).

### 10.58 Tailles de pile et répartition sur Forge 1.20.1, en direct

Table 1.20.1 ajoutée à `stack_sizes.py` : valeurs relues pour la 1.20.6, sans les objets que le jar client 1.20.1 ne connaît pas (`wolf_armor`, ajouté en 1.20.5, relevé en comparant la table aux modèles d’objets du jar). Comme en 1.20.6, une valeur ne sert qu’une fois qualifiée en jeu (`QUALIFIED`) ; un objet de mod n’est jamais couvert (le moteur garde alors la plus grande pile vue).

Essai du 2026-12-14, autorisé par le joueur : instance Forge 1.20.1 du joueur, solo, monde `MinecraftIA-Qualification-Mods` restauré, `en_us`, échelle 4.

| Essai | Résultat |
| --- | --- |
| Tailles de pile (procédure de 10.52) | Piles pleines posées par commande d’opérateur, puis un objet de plus par `/give` : lingot de fer, charbon, torche 64 ; perle de l’Ender, seau, boule de neige 16 ; seau d’eau 1. Coffre ouvert par `open` (confirmé), chaque pile pleine lue à cette quantité (cases 27 à 33) et chaque objet de plus dans une autre case de la barre d’action (54 à 60). Les sept valeurs sont ajoutées à `QUALIFIED["1.20.1"]`. |
| Répartition E6.5, mission `json --screen` | 16 lingots déposés vers un coffre contenant une pile de 56 : `open`, `transfer_exact`, `close` confirmés, « arrivée exactement celle prédite dans la destination (case vide et pile identique) », mission vérifiée. |
| Fermeture, restauration | Jeu fermé, monde restauré identique à la référence. |

Notes d’opérateur : une case sous le pointeur reste illisible (`case sous le curseur`), relue après déplacement du pointeur en zone neutre ; une session d’opérateur ne ferme pas un coffre qu’elle n’a pas ouvert (`close` hors catalogue), fermé alors par Échap.

Échelles 3 et 2 : voir 10.59.

### 10.59 Client moddé Forge 1.20.1 aux échelles 3 et 2, en direct

Essais du 2026-12-14, autorisés par le joueur : même instance et même monde moddé, restauré avant chaque échelle, `en_us`. Échelle automatique obtenue en redimensionnant la fenêtre (2752 × 900 : échelle 3 ; 2752 × 600 : échelle 2), sans changer aucun réglage du client ; l’échelle est confirmée par la lecture (« pas de 18 x 3 », « gabarits exacts, échelle 2 »). Coffre garni de cinq objets des mods et d’une pile de lingots.

| Étape | Échelle 3 | Échelle 2 |
| --- | --- | --- |
| `open`, `close` | Confirmés | Confirmés |
| `hover` 0 à 5 | Six noms lus (`Osmium Ingot`, `Andesite Alloy`, `Capacitor`, `Infused Alloy`, `Cogwheel`, `Iron Ingot`) | Idem |
| `learn` (deux appels) | Cinq objets des mods appris à cette échelle | Idem |
| Relecture du coffre | Objets des mods par empreinte exacte, lingots par gabarit, quantités justes | Idem |
| Dépôt de 16 lingots en mission `json --screen` | `open`, `transfer_exact`, `close` confirmés, arrivée exactement celle prédite (deux piles existantes), mission vérifiée | `open`, `transfer_exact`, `close` confirmés, arrivée exactement celle prédite (pile identique), mission vérifiée |

Le client moddé Forge 1.20.1 est ainsi qualifié aux échelles 4, 3 et 2 pour la lecture de F3 et du coffre, l’identification des objets des mods par survol, et le dépôt exact des objets vanilla dont la taille de pile est qualifiée.

Notes d’opérateur : (1) au premier passage à l’échelle 3, la relecture a refusé les cases (« curseur absent : objet porté non exclu ») parce que le script d’opérateur plaçait le pointeur hors d’une fenêtre de 900 pixels de haut, refus prudent attendu ; relue après correction du script. (2) Le même passage a réutilisé l’identifiant de mission `q1`, conservé dans la mémoire du monde depuis 10.58 : `mission_create` a été rejoué à l’identique et `mission_execute` refusé (« Cet identifiant désigne déjà une autre requête »), sans aucune entrée ; essai refait avec un identifiant neuf.

Dépôt d’un objet de mod : voir 10.60.

### 10.60 Dépôt d’un objet de mod, taille de pile inconnue, en direct

Essais du 2026-12-14, autorisés par le joueur : instance Forge 1.20.1 du joueur, solo, monde moddé restauré, `en_us`, échelle 4, missions `json --screen` (dépôt de lingots d’osmium de Mekanism, `mekanism:ingot_osmium`, identifiés par leur empreinte apprise en 10.56). La taille maximale de pile d’un objet de mod n’est jamais couverte par la table (`stack_sizes`) : le moteur applique la règle de 10.43, une pile identique de la destination n’est remplie que si la pile entière y tient avec certitude, la plus grande pile lue du même objet minorant la taille maximale.

| Cas | Attendu | Résultat |
| --- | --- | --- |
| A : 16 en main, coffre sans osmium (une case vide) | Arrivée dans la case vide | `open`, `transfer_exact`, `close` confirmés, « arrivée exactement celle prédite dans la destination (case vide) », mission vérifiée. |
| B : 8 en main, pile de 16 au coffre | Refus avant tout clic (16 + 8 non prouvable) | `transfer_exact` refusé avant tout clic (`stack_precondition`, « Pile identique dans la destination et taille maximale de pile inconnue : la répartition n’est pas prouvable, aucun clic ») ; mission restée en cours. |
| C : 16 et 64 en main, pile de 8 au coffre | Pile de 8 complétée à 24 (la pile de 64 lue prouve qu’une pile en tient au moins 64) | `open`, `transfer_exact`, `close` confirmés, « arrivée exactement celle prédite dans la destination (pile identique) », mission vérifiée. |

Le dépôt d’un objet de mod est donc qualifié sur ce client quand l’arrivée se prouve sans taille de pile : case vide, ou pile identique dont le total ne dépasse pas une pile déjà lue du même objet ; sinon il est refusé sans entrée, comme prévu.

Notes d’opérateur : (1) au premier passage, le jeu n’avait pas fini de charger quand le script a cliqué l’écran titre ; les missions ont été refusées sans entrée (« Écran non pris en charge », puis perte du premier plan) et les commandes de préparation tapées sur l’écran titre sont restées sans effet. (2) Après le refus du cas B, le coffre est resté ouvert (la manageuse d’essai s’arrête au premier refus) ; la préparation du cas C, tapée dans le menu, est restée sans effet et `open` a été refusé (« Capacité indisponible ») ; coffre fermé par Échap, cas C refait.

### 10.61 Parcours complet par une manageuse MCP, en direct

Essai du 2026-12-14, autorisé par le joueur : premier parcours depuis l’entrée publique MCP. Serveur `mc.py mcp --screen --world MinecraftIA-Qualification-Mods` enregistré dans la configuration MCP **locale** de Claude Code (`claude mcp add -s local`, hors Git) le temps de l’essai, puis retiré ; agent local Ollama 0.40.21 `qwen3.5:9b` (profil `gpu-standard`) ; une session Claude distincte joue l’IA manageuse et ne pilote que par les outils MCP. Client Forge 1.20.1 du joueur, solo, échelle 4, monde moddé restauré ; vue préparée par l’opérateur (F3, coffre visé). Demande du joueur : « Range mes 16 lingots de fer dans le coffre devant moi. »

| Étape | Résultat |
| --- | --- |
| `context`, `state`, `mission_create`, `mission_define` | Mission et cinq critères vérifiables enregistrés (coffre ouvert, effets d’`open` et de `transfer_exact`, plus de fer côté joueur, au moins 16 au coffre). |
| `delegate` (ouverture, agent local) | L’agent local choisit `open` ; **confirmé** sur le bon coffre. |
| `mission_execute` (dépôt), premier essai | **Refusé avant toute entrée** : « Une lecture récente de la session est nécessaire » ; la manageuse met plus de 1,5 s entre `state` et l’action. |
| `mission_execute` (dépôt), révision 2 | **Refusé avant toute entrée** : `transfer_exact` retiré du catalogue (`masked`, `menu.open_chest` manquant). |
| `mission_verify`, `mission_status` | Ouverture confirmée, dépôt non fait, mission `in_progress`, aucune attente. |

Cause : le moteur suppose une observation presque continue. L’identité du coffre ouvert est portée de lecture en lecture tant que deux lectures se suivent à moins de `max_open_gap` (5 s) ; entre deux appels de la manageuse (2 à 10 s de réflexion), elle expire, et le bloc visé lu dans F3 derrière le menu ne sert qu’à l’invalider. Décision du joueur : ne pas assouplir ces gardes, mais **déléguer une sous-mission à l’agent local**, comme le prévoit la finalité du produit. `delegate` accepte désormais `criteria.steps` (une à huit étapes enchaînées dans un seul appel, [sous-mission déléguée](manager.md#sous-mission-déléguée-delegate-avec-criteriasteps)) ; en simulation avec `qwen3.5:9b`, quatre étapes (visée, ouverture, prise, fermeture) sont confirmées en 2,4 s. Le parcours en jeu avec sous-mission reste à refaire.

Constat annexe : à la fin de la session manageuse, l’arrêt de son serveur MCP (`input_closed`) a créé le fichier d’arrêt d’urgence à la même seconde (garde-fou du moniteur d’entrées quand le processus se termine sans relâchement confirmé). Les tests du protocole sont alors refusés (`stopped`) jusqu’à `mc.py reset-stop`, levé ici après avoir attribué l’origine.

### 10.62 Parcours complet par une manageuse MCP, avec sous-mission déléguée

Essai du 2026-12-15, autorisé par le joueur : même demande, même configuration que 10.61 (Forge 1.20.1, solo, échelle 4, monde moddé restauré, serveur `mc.py mcp --screen` enregistré en configuration MCP locale le temps de l’essai, agent local `qwen3.5:9b`).

**Manageuse hébergée dans l’application de bureau : refus sans entrée.** Deux tentatives depuis une session de l’application Claude ont échoué avant toute entrée. Pendant la réflexion de la manageuse, l’application reprend le premier plan, Minecraft se met en pause (réglage du client), et le moteur refuse correctement `state` puis `delegate` (« La fenêtre du client n’est plus au premier plan »). Une mission créée lors de la seconde tentative est restée `in_progress`, sans requête. Le serveur de cette session gardait ensuite le verrou d’entrées : un second serveur refuse de démarrer (« Another adapter action is already running ») tant que la session n’est pas fermée. Sa fermeture (`input_closed`) n’a pas créé de fichier d’arrêt cette fois.

**Manageuse sans fenêtre (`claude -p`, outils limités au serveur MCP et à la lecture) : confirmé.** Minecraft garde le premier plan pendant tout l’essai (48,6 s).

| Étape | Résultat |
| --- | --- |
| `context`, `state` | Vue de jeu, fenêtre au premier plan, coffre [4,-60,10] visé. |
| `mission_create`, `mission_define` | Cinq critères : effets des étapes `#1` (`open`), `#2` (`transfer_exact`, dépôt de 16 `minecraft:iron_ingot`) et `#3` (`close`), vue de jeu, aucun coffre ouvert. |
| `delegate` avec `criteria.steps` (ouvrir, déposer, fermer) | **Confirmé, 3 étapes sur 3, en un seul appel de 14,7 s** (inférence comprise) : menu du coffre lu, case de 16 lingots ajoutée au coffre et vidée côté joueur, retour à la vue de jeu. |
| `mission_verify`, `mission_status` | `confirmed`, cinq critères sur cinq, rien en attente. |

Monde restauré **IDENTIQUE** ensuite ; serveur MCP retiré de la configuration locale. Constats de la manageuse, à traiter : un critère `inventory` sur le coffre n’est plus vérifiable une fois le coffre refermé (le dépôt est prouvé par l’effet de l’étape) ; `mission_status` n’expose pas la décision ni la durée d’inférence de l’agent local, et affiche `transfer_status: in_progress` pour une mission sans `transfer` ; `cursor_empty` vaut `false` en vue de jeu ; la qualification affichée par `context` (« solo vanilla ») ne mentionne pas encore Forge 1.20.1.

### 10.63 Parcours complet par une manageuse MCP en vanilla 1.20.6

Essai du 2026-12-15, autorisé par le joueur, sur `5a9dc49` (retours de la manageuse corrigés : `context.foreground`, codes `focus_lost` et `input_lock_held`, `local_agent`, `transfer_status` nul sans `transfer`, preuve différée d’un coffre refermé). Minecraft Java 1.20.6 vanilla, instance FTB, solo, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après ; serveur `mc.py mcp --screen --world MinecraftIA-Qualification` enregistré en configuration MCP locale le temps de l’essai ; agent local Ollama 0.40.21 `qwen3.5:9b` ; manageuse Claude **sans fenêtre** (`claude -p`, outils limités au serveur MCP et à la lecture). Vue préparée par l’opérateur : F3 ouvert, coffre simple [-5,-60,12] visé, 16 lingots de fer dans l’inventaire. Demande du joueur : « Range mes 16 lingots de fer dans le coffre devant moi. »

| Étape | Résultat |
| --- | --- |
| `context`, `state` | Vue de jeu, fenêtre au premier plan (`metadata.focused`), coffre visé ; `open`, `close`, `transfer_exact` exécutables. |
| `mission_create` (`transfer: null`), `mission_define` | Trois critères : coffre avec au moins 16 lingots, joueur sans lingot, aucun coffre ouvert. |
| `delegate` avec `criteria.steps` (ouvrir, déposer 16, fermer) | **Confirmé, 3 étapes sur 3, en un seul appel** ; `local_agent.inference_seconds` 4,1 s, 0,95 s et 0,67 s. |
| `mission_verify` (révision 1) | `in_progress` : critère du coffre **confirmé par la dernière lecture confirmée** (`evidence: last_container_reading`, lecture de l’étape de dépôt, 10,9 s) ; critère du joueur `unavailable` (inventaire illisible en vue de jeu). |
| `mission_define` (révision 2), `mission_verify`, `mission_status` | Critère du joueur remplacé par l’effet de l’étape de dépôt : `confirmed`, `transfer_status: null`. |

Essai de 53 s, sans fichier d’arrêt ; serveur retiré, Ollama arrêté, jeu fermé, monde restauré **IDENTIQUE**. Le parcours complet est donc qualifié en vanilla 1.20.6 comme sur Forge 1.20.1 (10.62). Constats de la manageuse, à traiter :

- `context.foreground` est absent quand `context` est le premier appel (aucune lecture encore faite) : la manageuse ne l’a jamais vu ;
- la preuve différée ne couvre que le coffre, pas l’inventaire du joueur relu dans la même observation ;
- `deposited_confirmed` reste à 0 pour une mission sans `transfer`, faute de pouvoir déclarer l’inventaire du joueur comme source ;
- aucun âge maximal n’est annoncé pour la preuve différée ;
- `offered: false` sur les capacités exécutables laisse la manageuse incertaine de l’acceptation d’un `delegate` ;
- `menu_slot_centers` répété dans chaque observation de `mission_status` et `request_status` rend les réponses très volumineuses.

### 10.64 Requalification du parcours MCP avec les ajouts de `c856d54`

Essai du 2026-12-15, autorisé par le joueur, sur `06d55cd` : même configuration et même demande que 10.63 (Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après, agent local `qwen3.5:9b`, manageuse sans fenêtre). La manageuse devait commencer par `context` sans `state`, poser un critère sur le coffre et un sur l’inventaire du joueur, puis lire `mission_status` avec et sans `summary`.

| Étape | Résultat |
| --- | --- |
| `context` (premier appel) | Lecture faite par `context` : `foreground` `ok: true` (`source: observation`, 0,19 s), `open`, `close`, `transfer_exact` exécutables **et** `offered`, pas d’`observation_error`. |
| `mission_create`, `mission_define` | Trois critères : coffre avec au moins 16 lingots, joueur avec 0 lingot, aucun coffre ouvert. (Un premier identifiant, déjà utilisé lors de 10.63 avec un autre contenu, a été refusé.) |
| `delegate` avec `criteria.steps` (ouvrir, déposer 16, fermer) | **Confirmé, 3 étapes sur 3** ; inférence 3,56 s, 0,97 s, 0,74 s. |
| `mission_verify` | **`confirmed` dès la première révision** : coffre par `last_container_reading`, joueur par `last_player_reading` (lecture de l’étape de dépôt, 2,9 s, `max_age_seconds: 300`), coffre fermé par la lecture courante. |
| `mission_status` | `confirmed` ; `confirmed_transfers` = un dépôt de 16 `minecraft:iron_ingot` vers [-5,-60,12]. |

Tailles mesurées dans le journal du serveur (réponse JSON-RPC complète, texte et `structuredContent`) : `context` 33 447 octets ; `mission_status` 38 999 octets sans `summary`, 32 143 avec (−18 %). Essai de 54 s, sans fichier d’arrêt ; serveur retiré, Ollama arrêté, jeu fermé, monde restauré **IDENTIQUE**.

Les ajouts de `c856d54` sont qualifiés en jeu sur ce client. Constats de la manageuse : `taken_confirmed`/`deposited_confirmed` restent à 0 sans `transfer` alors que `confirmed_transfers` porte le dépôt ; `summary` réduit peu (observations complètes avant et après chaque étape, configuration et étapes répétées) ; `context` volumineux, surtout à cause des mesures détaillées du profil local ; le critère d’état n’indique pas d’âge ; le refus d’un `mission_id` déjà utilisé ne dit pas ce qui diffère.

### 10.65 Requalification du parcours MCP avec les réponses résumées

Essai du 2026-12-15, autorisé par le joueur, sur `9fcff40` (ajouts de `aef7b13`) : même configuration et même demande que 10.63 et 10.64 (Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après, agent local `qwen3.5:9b`, manageuse sans fenêtre). Consigne : `context` et `mission_status` avec `summary`, création d’abord avec un identifiant déjà utilisé, critères sur le coffre, le joueur et l’état.

| Étape | Résultat |
| --- | --- |
| `context` (`summary: true`, premier appel) | Lecture faite par `context`, capacités et profil résumé suffisants. |
| `mission_create ranger-fer-16` | **Refusé `mission_id_conflict`** : champ `objective` différent, date de création et objectif existant indiqués ; la manageuse a lu l’ancienne mission (`confirmed`, autre session) puis créé `ranger-fer-16-s2`. |
| `mission_define`, `delegate` avec `criteria.steps` | Quatre critères ; sous-mission **confirmée, 3 étapes sur 3** (inférence 3,4 s, 0,9 s, 0,7 s). |
| `mission_verify` | **`confirmed` à la première révision** : coffre `last_container_reading` et joueur `last_player_reading` (tick 42, 2,9 s, `max_age_seconds: 300`), dépôt `action_effect`, coffre fermé `current_reading` (tick 55, 0,17 s). |
| `mission_status`, `request_status` (`summary: true`) | Suffisants sans réponse complète : comptes du coffre et du joueur avant et après le dépôt, `null` en vue de jeu ; compteurs de transfert `null`, `confirmed_transfers` avec le dépôt de 16. |

Tailles mesurées dans le journal du serveur (réponse JSON-RPC complète, texte et `structuredContent`) : `context` résumé 18 499 octets (33 447 complet en 10.64) ; `mission_status` résumé 13 473 octets (38 999 complet et 32 143 avec l’ancien `summary` en 10.64) ; `request_status` résumé 3 208 octets. Essai de 58 s, sans fichier d’arrêt ; serveur retiré, Ollama arrêté, jeu fermé, monde restauré **IDENTIQUE**.

Les ajouts de `aef7b13` sont qualifiés en jeu sur ce client. Constats : la mémoire du monde (`reports/`) n’est pas restaurée avec le monde, si bien que les missions des essais précédents restent visibles ; le refus `mission_id_conflict` pourrait donner le statut de la mission existante ; aucune `source` « joueur » dans `transfer` ; la différence entre `{}` (lu, vide) et `null` (non lu) gagnerait à figurer dans la description des outils ; `age_seconds` d’un condensé est recalculé à chaque appel depuis l’horodatage de la requête.

### 10.66 Intervalle minimal entre deux clics (E8.0)

Mesure du 2026-12-15, autorisée par le joueur, pour dimensionner la fabrication rapide et la prise partielle ([conception E8](fabrication-cuisson.md)). Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, 120 images par seconde, monde `MinecraftIA-Qualification` restauré avant et après. Coffre ouvert par `screen-session` (`open`), 64 lingots de fer donnés par commande. Script d’opérateur local : saisie de la pile, clics droits par `SendInput` (appui de la moitié de l’intervalle, 30 ms au plus), retour du reste, lecture complète par `mc.py json --screen` après chaque série. Aucun code du moteur modifié.

**Clics répétés sur une même case** (un objet par clic droit) :

| Intervalle | Clics | Durée | Posés |
| --- | --- | --- | --- |
| 100 ms | 12 | 1,13 s | 12 |
| 50 ms | 12 | 0,58 s | 12 |
| 30 ms | 12 | 0,35 s | 12 |
| 20 ms | 12 | 0,23 s | 12 |
| 10 ms | 12 et 16 | 0,12 s et 0,16 s | 12 et 16 |
| 5 ms | 16 | 0,08 s | 16 |
| 3 ms | 16 | 0,05 s | 16 |
| 1 ms | 16 | 0,02 s | 16 |

**Déplacement du pointeur puis clic droit sur des cases différentes** (un objet dans chacune de 4 cases vides) :

| Attente après déplacement | Durée | Cases à 1 objet |
| --- | --- | --- |
| 20 ms | 0,12 s | 4 / 4 |
| 10 ms | 0,06 s | 4 / 4 |
| 5 ms | 0,03 s | 4 / 4 |
| 2 ms | 0,01 s | **1 / 4** : un objet dans la bonne case, deux dans une case voisine, un clic perdu |

Le curseur était vide et le menu ouvert à la fin de chaque série. Conclusions pour E8 : sur une même case, aucun clic n’est perdu jusqu’à 1 ms ; un déplacement exige une attente avant le clic (5 ms fiable ici, 2 ms insuffisant : le clic part à l’ancienne position). Retenir provisoirement **10 ms après chaque déplacement et 5 ms entre clics sur une même case**, avec la vérification complète par lot qui détecte un clic perdu ou déplacé. Une fabrication d’entonnoir (environ 8 clics, 6 déplacements) tient alors en moins de 0,2 s de clics, plus les lectures. Mesure faite en solo à 120 images par seconde seulement : à requalifier avec une fréquence d’images plus basse, sur Forge et sur serveur (latence).

### 10.67 Lecture de l’établi et du four en jeu (E8.1)

Essai du 2026-12-15, autorisé par le joueur, sur `aeffab5`. Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt. Établi puis four posés par commande à la place d’un bloc d’herbe devant le joueur (`/setblock`), objets donnés par commande, interfaces ouvertes par clic droit de l’opérateur, lectures par `mc.py observe` (lecture seule, aucune entrée du moteur), pointeur garé hors du menu. Aucune fabrication ni cuisson : seule une bûche est posée dans la grille (le résultat n’est pas pris), et le fer brut puis le charbon sont placés **séparément** dans le four, puis repris.

| Interface et état | Lecture du moteur | Conforme |
| --- | --- | --- |
| Établi vide, inventaire : 3 bûches de chêne, 20 lingots | 46 cases, interface `crafting` ; grille et résultat vides ; lingots `minecraft:iron_ingot` ×20 ; bûches : quantité 3, objet **illisible** | oui, sauf l’icône de la bûche |
| Établi, 1 bûche au centre de la grille | case 5 (centre, rôle `CRAFTING_GRID`) quantité 1, objet illisible ; case résultat `minecraft:oak_planks` ×4 (empreinte de calibration) | oui, sauf l’icône de la bûche |
| Four vide, inventaire : bûches, lingots, 8 fer brut, 2 charbons | interface `furnace` ; entrée, combustible et sortie vides ; `raw_iron` ×8, `coal` ×2, lingots ×20 | oui |
| Four, fer brut en entrée (sans combustible) | case 0 (`FURNACE_INPUT`) `raw_iron` ×8 | oui |
| Four, charbon en combustible (sans entrée) | case 1 (`FURNACE_FUEL`) `coal` ×2 | oui |
| Flèche de progression du four, au repos, dans les cinq lectures | **illisible** : « colonne ni vide ni remplie » | non |

Constats :

1. **Flèche du four illisible sur un vrai écran.** `_read_progress` (`screen_menus.py`) exige que chaque colonne de la zone `arrow` soit entièrement de la couleur vide ou pleine ; la vraie flèche est une forme posée sur le fond du menu, donc chaque colonne mêle les deux. La lecture n’a été qualifiée que sur captures synthétiques. À corriger en E8.3, avec un masque de la flèche (pixels de la forme seulement), et à qualifier pendant une vraie cuisson.
2. **Icône de la bûche de chêne non identifiée** (« texel non uniforme hors zones neutralisées »), dans l’inventaire comme dans la grille : les objets-blocs sont dessinés en perspective et ne se reconnaissent que par une empreinte de calibration (c’est le cas des planches, reconnues). Il faut calibrer les icônes des objets-blocs utiles aux fabrications (bûches, planches de chaque essence, coffre, établi, four…), conformément à la décision D1 : la quantité reste lue, l’objet est inconnu, et le moteur refuse donc prudemment toute action qui en dépendrait.
3. Rôles des cases (`menu_roles.py`) conformes à l’écran pour la grille, le résultat, l’entrée, le combustible et l’inventaire ; la sortie n’a été vue que vide (aucune cuisson). Le curseur porté n’est pas exposé par `observe` (`cursor_empty` absent de cette sortie).

### 10.68 Apprentissage des icônes des bois et de l’établi

Essai du 2026-12-15, autorisé par le joueur, sur `493127d`, pour lever le constat 2 de 10.67. Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt. Aucun code modifié : seule la calibration locale d’icônes (`reports/screen/`, hors Git, sauvegardée avant l’essai) est enrichie, par la commande existante `learn` de `screen-session` (survol sans clic, nom lu dans l’infobulle et le fichier de langue).

- Objets donnés par commande dans l’inventaire : les bûches des huit essences d’arbre (chêne, épicéa, bouleau, jungle, acacia, chêne noir, palétuvier, cerisier), les planches des sept essences autres que le chêne (déjà connues) et l’établi ; coffre ouvert par `open`.
- Quatre appels `learn` par session (au plus 4 survols par appel, 12 par session) : **16 empreintes apprises sur 16**, aucun échec ni ambiguïté. Un appel sans pile restante répond `nothing_learned`.
- Contrôle dans l’établi, après fermeture du coffre (lecture `mc.py observe`) : les 16 objets sont identifiés dans l’inventaire (« empreinte exacte (calibration) »), ainsi qu’une bûche d’épicéa posée dans la grille et le résultat `minecraft:spruce_planks` ×4. Les empreintes apprises dans le menu du coffre servent donc aussi dans l’établi.

La calibration connaît maintenant, pour ce profil (vanilla 1.20.6, échelle 4) : bûches et planches des huit essences, coffre, établi, four, plus les blocs appris auparavant. Non couverts : bambou, essences du Nether (tiges), bûches écorcées, et tout autre profil (échelle, pack, Forge), à apprendre de la même façon au besoin — automatiquement en mission par l’apprentissage de 10.54, dans la limite de `max_hover_per_mission`.

### 10.69 Prise partielle et fabrication rapide en jeu (E8.2)

Essai du 2026-12-15, autorisé par le joueur, sur `cb07870`. Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, 120 images par seconde, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt. Établi posé par commande, objets donnés par commande (20 lingots, 4 coffres, 4 bûches de chêne, 16 planches de chêne), établi ouvert par l’opérateur, commandes `split` et `craft` de `screen-session` avec la configuration qui déclare `client_jar` (recettes lues dans le jar). Durées : premier au dernier événement du journal de la commande, lectures comprises.

| Commande | Résultat | Clics | Lectures | Durée |
| --- | --- | --- | --- | --- |
| `split 10 5 1` (pointeur garé hors du fond du menu) | refus `cursor_not_empty`, aucun clic | 0 | 1 | — |
| `split 10 5 1` (pointeur sur le fond) | **effet correct** (5 lingots en grille, 15 restants, curseur vide) mais suspension `other_state` : la case résultat affiche 9 pépites | 7 | 2 | — |
| `craft hopper 1`, grille non vide | refus `grid_not_empty`, aucun clic | 0 | 1 | — |
| `craft hopper 1` | `done` : 5 lingots et 1 coffre consommés, 1 entonnoir produit | 11 | 3 | 2,42 s |
| `craft hopper 3` | `done`, exact (une seule prise Maj + clic) | 17 | 3 | 2,47 s |
| `craft chest 2` | `done`, exact | 17 | 3 | 2,58 s |
| `craft hopper 1`, sans lingots | refus `ingredients_insufficient`, aucun clic | 0 | 1 | — |
| `craft oak_planks 2` (établi) | `done`, exact | 5 | 3 | 1,27 s |
| `craft oak_planks 1` (grille 2 × 2 de l’inventaire) | grille vidée, état d’origine, puis suspension `unreadable_slot` | 4 | 5 | 2,33 s |

La fabrication dans l’établi est **exacte** dans tous les cas, la case résultat est lue avant la prise, les refus partent avant tout clic, et les produits arrivent dans la barre d’action. Constats :

1. **Durée : 2,4 s par lot au lieu de 1 s visé.** Dans `craft hopper 3`, les huit visites de remplissage prennent 1,6 s (125 à 250 ms chacune) : la garde légère capture et confirme le menu à **chaque visite**, alors que les attentes prévues ne font que 15 ms par visite. Les trois lectures complètes coûtent environ 0,2 s chacune. Une série reste en revanche presque gratuite : 3 entonnoirs prennent le même temps qu’un seul. Piste : garde Win32 sans capture entre les visites (fenêtre, focus, arrêt d’urgence) et confirmation d’écran seulement au début et à la fin du remplissage.
2. **Curseur non prouvé vide hors du fond du menu.** Avec le pointeur garé au point neutre (hors du panneau), `cursor_empty` est illisible et `split` refuse ; le moteur ne gare pas le pointeur dans ce cas car aucune case n’est masquée (`needs_parking` faux). La lecture doit aussi garer le pointeur quand `cursor_empty` est illisible. Un point du fond proche du livre de recettes de l’inventaire a même été lu « curseur non vide » sans objet porté (capture d’opérateur `e82-faux-porte`).
3. **`split` vers la grille d’un établi** : la case résultat change avec le contenu de la grille ; la vérification de `split` doit l’ignorer (ou l’attendre) quand une destination est une case de grille.
4. **Grille 2 × 2 de l’inventaire inutilisable en l’état** : les cases d’armure et de seconde main vides, dessinées avec une silhouette, sont lues illisibles (« quantité 1 », aucun gabarit), soit 5 cases non lues pour une tolérance de 4. Le moteur a vidé la grille et suspendu sans dommage. Il faut reconnaître ces silhouettes comme cases vides.

### 10.70 Requalification de `split` et `craft` après les corrections de 10.69

Essai du 2026-12-15, autorisé par le joueur, sur `7be968b` (corrections `624c387`). Mêmes conditions que 10.69 : Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, 120 images par seconde, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt, mêmes objets. Cette fois, le pointeur est **laissé hors du panneau** (point neutre de l’opérateur) avant chaque série de commandes.

| Commande | Résultat | Clics | Lectures | Durée (10.69) |
| --- | --- | --- | --- | --- |
| `split 10 5 1` (établi, pointeur hors du panneau) | `done` : pointeur garé par le moteur, 5 lingots en grille, case résultat ignorée | 7 | 3 | 1,02 s (suspendu) |
| `split 10 2 2 3` | `done` | 6 | 2 | 0,81 s |
| `craft hopper 1` | `done`, exact | 11 | 4 | 1,97 s (2,42 s) |
| `craft hopper 3` | `done`, exact | 17 | 3 | 1,98 s (2,47 s) |
| `craft chest 2` | `done`, exact | 17 | 3 | 2,03 s (2,58 s) |
| `craft oak_planks 2` (établi) | `done`, exact | 5 | 3 | 1,05 s (1,27 s) |
| `craft oak_planks 1` (grille 2 × 2 de l’inventaire) | `done`, exact : silhouettes d’armure et de seconde main lues vides | 4 | 4 | 1,25 s (suspendu) |
| `split 12 1 1 2` avec une seule bûche | refus `quantity_too_large`, aucun clic | 0 | 1 | — |

Dans l’inventaire, le point proche du bouton du livre de recettes qui donnait « curseur non vide » sans objet porté rend désormais « illisible » ; un autre point du fond aussi. Les quatre constats de 10.69 sont levés.

**Durée : 2,0 s par lot au lieu de 1 s visée.** Les visites sans capture prennent encore 95 à 250 ms (`craft hopper 3` : remplissage 1,33 s pour huit visites, puis 0,2 s par lecture). Cause identifiée dans le contrôleur : chaque déplacement du pointeur (`runtime/minecraft_control.py`, ligne 338) attend **50 ms fixes** après `SetCursorPos`, encadrées de deux gardes de fenêtre, au lieu des 10 ms mesurées en 10.66 ; s’y ajoute la granularité de `time.sleep` sous Windows (environ 15,6 ms), qui allonge chaque attente de 5 ou 10 ms. Pistes : attente de stabilisation paramétrable pour les lots (10 ms) et attentes courtes à haute résolution, sans dépendance nouvelle ; à requalifier.

### 10.71 Durée des lots après le nouveau rythme

Essai du 2026-12-15, autorisé par le joueur, sur `3e668c9` (rythme `6f25305` : stabilisation du pointeur 10 ms, appui 10 ms, attente précise, une garde par étape). Mêmes conditions que 10.70 : Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, 120 images par seconde, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt, mêmes objets, pointeur laissé hors du panneau avant chaque série. Pendant la préparation, Minecraft a perdu le focus une fois et s’est mis en pause (origine non établie) ; la commande d’opérateur s’est arrêtée sur la garde de fenêtre, `maintain pause_exit` a repris, puis la préparation a été refaite.

Durées mesurées comme en 10.69 et 10.70, du premier au dernier événement du journal de la commande (la toute première lecture, avant la décision, n’y figure que lorsque le moteur gare le pointeur).

| Commande | Résultat | Clics | Lectures | Durée (10.70) |
| --- | --- | --- | --- | --- |
| `split 10 5 1` (établi) | `done`, exact | 7 | 3 | 0,66 s (1,02 s) |
| `split 10 2 2 3` | `done`, exact | 6 | 2 | 0,45 s (0,81 s) |
| `craft hopper 1` | `done`, exact | 11 | 4 | 1,13 s (1,97 s) |
| `craft hopper 3` | `done`, exact | 17 | 3 | 1,05 s (1,98 s) |
| `craft chest 2` | `done`, exact | 17 | 3 | 1,03 s (2,03 s) |
| `craft oak_planks 2` (établi) | `done`, exact | 5 | 3 | 0,80 s (1,05 s) |
| `craft oak_planks 1` (grille 2 × 2) | `done`, exact | 4 | 4 | 0,88 s (1,25 s) |

Aucun clic perdu ni mal placé avec l’appui de 10 ms et la stabilisation de 10 ms. Dans `craft hopper 3`, les huit visites de remplissage prennent 0,45 s (contre 1,33 s), les visites sans capture 15 à 60 ms ; le reste est fait de trois lectures d’environ 0,2 s. Un lot de fabrication est donc **autour de 1 s**, quel que soit le nombre d’exemplaires : l’objectif de D2 est atteint pour ce profil (solo, 120 images par seconde). Pistes restantes, non nécessaires : stationnement (50 ms) et attentes autour de Maj (2 × 30 ms), à ne raccourcir qu’après mesure. À requalifier à fréquence d’images plus basse, sur Forge et sur serveur.

### 10.72 Cuisson au four en jeu (E8.3)

Essai du 2026-12-15, autorisé par le joueur, sur `035fc6a` (E8.3 `4025e10`). Minecraft Java 1.20.6 vanilla, FTB, solo, échelle 4, 120 images par seconde, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), aucun fichier d’arrêt. Four posé par commande, 8 fer brut et 1 charbon donnés par commande, four ouvert par l’opérateur, pointeur hors du panneau, une seule session `screen-session` (configuration avec `client_jar`) pour toute la cuisson.

| Temps (s) | Commande | Résultat |
| --- | --- | --- |
| 0 | `smelt raw_iron 8` | `in_progress` / `smelt_started` : 8 fer brut et 1 charbon chargés (4 clics, 7 lectures), **80 s annoncées** |
| 4 | `collect` | refus `not_ready`, aucun clic (8 restent à cuire) |
| 13 à 76 | `smelt_status` toutes les 9 s | `cooking` : entrée 7, 6, 6, 5, 4, 3, 2, 1 ; sortie 1 à 7 ; flamme lue de 0,92 à 0,08 ; aucun clic |
| 85,5 | `smelt_status` | `complete` / `all_cooked` (sortie 8) |
| 87,5 | `collect` | `done` / `collect_done` : 8 lingots dans l’inventaire, 1 Maj + clic, 2 lectures |

Durée réelle : la dernière cuisson est terminée entre 76 s et 84 s après le démarrage, conforme aux 80 s annoncées (8 × 10 s). Au repos, la flèche est lue 0 (« 0/22 colonnes de la forme ») : le constat 1 de 10.67 est levé pour le repos. Une seconde cuisson (4 fer brut) puis une troisième (3 fer brut, sortie déjà occupée par un lingot) ont démarré et été suivies de la même façon ; un refus `fuel_insufficient` sans clic a été obtenu quand le charbon manquait.

Constats :

1. **Flèche illisible pendant la cuisson** : `progress` est `null` dans presque toutes les lectures en cours de cuisson (lue 1,0 une seule fois, 0 au repos). Le suivi reste juste grâce aux quantités et à la flamme, mais la flèche ne sert pas encore. Trois captures en pleine résolution de la flèche en cours ont été prises (`captures/qualification-e6/operateur/fleche-1.png` à `-3.png`, hors Git) pour la correction.
2. **Four modifié de l’extérieur non essayé** : le script d’opérateur qui devait vider l’entrée pendant la cuisson lit l’écran par `mc.py observe`, qui attend le verrou d’entrées tenu par la session ; il ne s’est pas exécuté. À refaire avec des clics d’opérateur sans lecture du moteur.

### 10.73 Flèche du four et four modifié de l’extérieur

Essai du 2026-12-15, autorisé par le joueur, sur `2700e36` (correction de la flèche `0ff8b5f`). Mêmes conditions que 10.72 (Minecraft Java 1.20.6 vanilla, solo, échelle 4, monde restauré avant et après, IDENTIQUE, aucun fichier d’arrêt). 6 fer brut et 1 charbon ; une seule session ; pendant la cuisson, l’opérateur vide l’entrée du four par Maj + clic, sans aucune lecture du moteur.

| Temps (s) | Commande | Lecture |
| --- | --- | --- |
| 0 | `smelt raw_iron 6` | `smelt_started` (4 clics), 60 s annoncées |
| 2,2 à 11,3 | `smelt_status` toutes les 3 s | flèche **0,05 → 0,36 → 0,73 → 1,0**, entrée 6, flamme 1,0 → 0,92 |
| 14,3 à 20,4 | `smelt_status` | 1 lingot sorti, flèche **0,27 → 0,64 → 0,95** |
| ≈ 23 | opérateur : Maj + clic sur l’entrée | (hors moteur) |
| 30,4 | `smelt_status` | `modified` / `furnace_modified` : « Conservation rompue : entrée 0, sortie 2… » |
| 30,8 | `collect` | refus `furnace_modified`, **aucun clic** |

La flèche est désormais lue pendant toute la cuisson, croissante sur chaque objet (environ 10 s par objet) ; le constat 1 de 10.72 est levé. Un four modifié de l’extérieur est détecté par la conservation des quantités et `collect` refuse de récupérer à l’aveugle (constat 2 de 10.72 levé).

### 10.74 Heure du jeu et sommeil (E8.4)

Essais du 2026-12-15, autorisés par le joueur, sur Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché. Monde `MinecraftIA-Qualification` restauré avant et après chaque essai (IDENTIQUE), aucun fichier d’arrêt. Lit posé par l’opérateur (`/setblock`) en -5 -60 11, `/time set 13000` par l’opérateur, configuration de session avec `bed` et `pause_stops_time: true`. Une seule session d’opérateur par essai, `time` toutes les 0,5 à 1 s ; premier sommeil fait à la main par l’opérateur (clic droit hors moteur).

Quatre défauts trouvés en jeu, corrigés puis rejoués sur captures et en session :

1. Écran du lit non reconnu de nuit : la barre de saisie était cherchée par la luminosité du monde (`785687f`, puis comparaison par blocs jusqu’à 25 % de luminosité, `63bff8d`).
2. Image noire de fin de fondu et transitions lit/jeu : le sommeil suivi était effacé (`785687f`).
3. Historique du chat de l’écran du lit recouvrant la colonne gauche de F3 (position, dimension) : sommeil perdu (`6df54e4`, entrée et sortie du lit toujours lues).
4. Premier sommeil d’un monde restauré : écran du lit lu « autre écran », très probablement à cause de la notification grise de l’avancement « Sweet Dreams » en haut à droite (`21eb8f3` ; hypothèse confirmée par le passage de l’essai suivant, non prouvée par capture).

Résultat de l’essai final (`21eb8f3`) :

| Mesure | Résultat |
| --- | --- |
| `time` avant tout réveil | inconnue, « aucun réveil vérifié » |
| `sleep` de nuit sans réveil observé | refus `phase_unknown`, aucun clic |
| Sommeil manuel | « sommeil observé, aube non encore vue », puis heure connue 7,7 s après le clic : tick 12, incertitude ±42 |
| Dérive sur 10 min | ≈ 20 ticks/s ; incertitude ±42 → ±145 à 582 s, ±172 à 843 s |
| Pause de 30 s (Échap, solo) | compteur arrêté pendant la pause (+27 ticks en 15 s autour de la reprise) |
| `/tp` par le chat (≈ 2 s hors vue de jeu) | incertitude ±42 → ±76 |
| Nuit annoncée par l’estimation | `night: true` à partir du tick estimé ≈ 12 700 (seuil vanilla 12 542 à ±155 près) |
| `sleep` de jour, puis toute la nuit (65 essais jusqu’au tick ≈ 16 000) | refus `phase_unknown` : le ciel reste « indécidable » de nuit avec F3 et le regard baissé (27°) vers le lit |

Constats ouverts :

- **`sleep` jamais accepté par le moteur** : il exige une phase « nuit » recoupée par le ciel ; l’estimation de l’heure dit nuit, mais `visual_phase` ne décide pas le ciel nocturne dans cette vue (F3 et regard vers le lit). Décision à prendre (voir `etat.md`).
- De jour, le refus est aussi `phase_unknown` et non `not_night`, pour la même raison.
- Le premier sommeil d’une session neuve reste manuel (l’heure n’est ancrée que par un réveil observé).
- Non mesurés : seuil de nuit sous la pluie, F8 pendant l’attente du réveil, message de la barre d’action (monstres impossibles en Paisible).

### 10.75 `sleep` par le moteur, regard levé et réveil (E8.4)

Essais du 2026-12-16, autorisés par le joueur, sur Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché. Monde `MinecraftIA-Qualification` restauré avant et après chaque essai (IDENTIQUE), aucun fichier d’arrêt. Lit autorisé posé par l’opérateur, joueur à 2 blocs le visant (tangage 27,1°), heure réglée par commande d’opérateur.

Le regard levé (`7e799e6`, recalé sur captures réelles en `3abec51`) a d’abord été essayé seul : aller-retour 9,6 à 9,8 s, regard rendu, refus `not_night` de jour sans clic ; de nuit le ciel était d’abord indécidable, d’où le recalage.

Quatre défauts trouvés en jeu sur le chemin complet, corrigés puis rejoués :

1. Preuve du coucher refusée parce que la ligne F3 du bloc visé disparaît à l’écran du lit (« Champs non validés ») : champs masqués ou illisibles inconnus à l’écran du lit seulement (`1475c2e`).
2. Preuve refusée par les limites de session : à l’entrée au lit le jeu déplace le joueur et fait pivoter la vue (relevé en jeu : `stationary: false`, lacet et tangage 0) ; l’immobilité n’est plus exigée à l’écran du lit, le message nomme le contrôle en échec (`ec45576`).
3. Réveil non reconnu : vue horizontale au réveil, ciel indécidable. Décision du joueur : réveil inféré de la sortie du lit (`24c38d2`).
4. Réveil inféré jamais déclenché : la trame prise par le clic rompait la suite stricte des numéros avant le premier écran du lit, le coucher n’était pas suivi. Établi en rejouant 54 trames réelles d’un cycle complet ; transition jeu → lit bornée à 1 s (`d0b1f64`).

Résultat de l’essai final (`d0b1f64`, 18 min, une seule session) :

| Moment | Commande | Résultat |
| --- | --- | --- |
| 1 s (tick 18000, session neuve) | `sleep` | regard levé 9,6 s, ciel « nuit », regard rendu, un clic, `confirmed` (écran du lit), réveil `woke` après 14 lectures, heure connue (tick 0) |
| 62 s (jour, heure connue) | `sleep` | refus `not_night`, aucun mouvement |
| 41 à 137 s | `time` toutes les 9 s | incertitude ±287 → ±1 159 ticks, puis heure inconnue à 146 s (« incertitude trop grande ») |
| 967 s (nuit, heure inconnue) | `sleep` | regard levé 9,6 s, `confirmed`, réveil `woke` |

Constats :

- `sleep` est qualifié en vanilla solo avec le regard levé : trois sommeils confirmés (dont un dans un essai interrompu à cause du suivi du réveil), aucun renvoi.
- **L’heure ne reste connue que si la session lit l’écran au moins toutes les 2 s** (`CONTINUOUS_GAP`) : entre deux lectures plus espacées, la borne basse n’avance pas (pause possible en solo). Décision du joueur (option C) : garder cette règle ; `sleep` lève le regard quand l’heure est inconnue. Le cas « heure connue de nuit, sans regard levé » reste prouvé en simulation seulement.
- Le ciel de jour reste décidable à l’horizontale environ 7 rafales sur 10 (rejeu des trames réelles) ; la notification du tutoriel en haut à droite ne gêne pas la lecture.
- Non mesurés : sortie manuelle du lit (« Leave Bed ») et sa base fausse, seuil de nuit sous la pluie, message de la barre d’action.

### 10.76 Sous-missions E8.5 en jeu : fabrication, cuisson, arrêt et reprise

Essais du 2026-12-16 et du 2026-12-17, autorisés par le joueur, sur Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché. Monde `MinecraftIA-Qualification` restauré avant et après chaque essai (IDENTIQUE). Établi, four et coffre rempli (25 lingots, 10 bûches de chêne, 2 × 8 fer brut, 2 × 1 charbon) posés par commande d’opérateur ; joueur à l’origine, à portée des trois blocs. Manageuse : script d’opérateur sur `mc.py json --screen` (boucle à un seul fil, `delegate` avec `criteria.goal`).

Défauts trouvés en jeu et corrigés avant l’essai final :

1. `target` absent du backend écran : un but à deux stations était bloqué (`2dda32f`, visée calculée depuis F3).
2. Menu de l’établi qui recouvre F3 : preuve d’ouverture refusée, `open` incertain (`2e75c40`).
3. **Ouverture de l’établi faite mais notée refusée** (« Identifiant de mémoire invalide : dimension ») : la portée mémoire venait de la preuve sous le menu. Corrigé (`b4b073f`) : portée de la session, et un échec d’enregistrement après l’entrée donne `uncertain`, jamais `refused`.
4. Fabrication de 40 planches refusée avant tout clic (taille de pile non qualifiée) : tailles de pile apprises en observant le jeu, fabrication découpée en lots (`1bedb2d`, décision du joueur du 2026-12-17).
5. Rotation par impulsions de 7° avec une lecture entre chacune : un seul mouvement puis au plus deux corrections (`d3b7d2c`).

Une attente restée incertaine (défaut 2) bloquait toute nouvelle sous-mission dans une session suivante (mémoire hors monde restauré) : abandonnée par `mc.py abandon` avec l’accord du joueur.

Résultat de l’essai final (`d3b7d2c`) :

| Temps (s) | Requête | Résultat |
| --- | --- | --- |
| 1,6 | `recipe` entonnoir × 5 | recette et nomenclature, sans observation |
| 1,6 | `delegate` but `craft` 5 entonnoirs | `in_progress` immédiat, 120 s annoncées ; `state` refusé `sub_mission_active` avec le délai restant |
| 19,8 | `request_status` | **`succeeded`** : 5 entonnoirs, 10 actions, 18,1 s (coffre, visée de l’établi, fabrication en lots, aucune entrée renvoyée) |
| 19,8 | `delegate` but `smelt` 8 fer brut, coffre → four → joueur | `in_progress`, 218 s annoncées (80 s de cuisson) |
| 120 | `request_status` | **`succeeded`** : 8 lingots, 10 actions, 97,3 s ; attente faite de lectures sans entrée |
| 120 | `delegate` seconde cuisson | `in_progress` |
| 152 | fichier d’arrêt créé par l’opérateur pendant l’attente | sous-mission `stopped`, serveur fermé (`closed / stopped`), aucune entrée de plus ; menu du four resté ouvert |
| — | nouveau serveur, `delegate` `resume` | refus `observation_unavailable` tant que le menu du four est ouvert (vue de jeu exigée) ; après Échap par l’opérateur : **`succeeded`**, 8 lingots récupérés en 3,3 s |

Visée en jeu : un mouvement (≈ 420 à 480 counts) puis une correction de 9 à 25 counts, bloc relu par F3 en 0,6 à 0,7 s par visée, sans ajustement supplémentaire.

Constats :

- Les sous-missions sans choix sont qualifiées en vanilla solo : fabrication à plusieurs étapes et cuisson complète, suivi et refus des observations pendant la sous-mission, arrêt d’urgence et reprise sans duplication.
- Un arrêt d’urgence ferme le serveur : la manageuse perd la connexion et ne reçoit pas le compte rendu `stopped` (il est en mémoire et dans le journal).
- La reprise exige la vue de jeu : un menu laissé ouvert par l’arrêt doit être fermé avant (par le joueur ou un pas `close`).
- Rejouer un `delegate` avec un identifiant déjà connu rend l’ancien résultat (idempotence voulue) : la manageuse doit prendre des identifiants neufs.
- Le délai annoncé est très prudent (120 s pour 18 s réelles ; 218 s pour 97 s).
- Non mesurés : objets moddés, serveur, buts à choix (profil du modèle local en boucle non mesuré), sommeil dans une sous-mission.


### 10.77 Garde du clic en un passage (simulation)

Constat de l'essai E8.5 (10.76) : pour un `transfer_exact`, le pointeur allait trois fois sur la case (survol de l'infobulle puis garage ; garde du clic : survol, garage de référence, survol ; Maj + clic) puis garait pour la preuve, ce qui donnait un mouvement saccadé. Décision du joueur : un seul passage. **Niveau de preuve : simulation seulement** (aucune entrée réelle, aucun Minecraft, aucun modèle).

**Déroulé avant.** `transfer_exact` avec confirmation par infobulle : lecture garée < `_confirm_source` (`hover_slot` : déplacement vers la case, trame, lecture de l'infobulle, retour au point de stationnement, nouvelle lecture garée) < `ClickSequencer.click` (déplacement vers la case et trame survolée, déplacement vers le point de stationnement et trame de référence garée, déplacement vers la case et trame survolée) < trame de l'exécuteur < Maj + clic < garage et lecture distincte. Confirmations de la politique : survol, garée, survol.

**Déroulé après.** Lecture garée (`ScreenRead`, sa trame est la **référence**) < **un** déplacement vers la case < trame survolée (surbrillance de la bonne case contre la référence, infobulle lue sur cette même trame quand la confirmation par infobulle est exigée) < seconde trame survolée, pointeur immobile < contrôle de la politique < trame que l'exécuteur prend juste avant l'appui (`confirm`, inchangé) < Maj + clic < garage et lecture distincte qui prouve l'effet (inchangés). Chaque trame survolée doit montrer l'intérieur de la case exactement égal à celui de la référence sous le voile mesuré (`hovered_slot_thumbnail`, ou `carried_slot_thumbnail` pour une pose) : une case qui a changé entre la lecture et le survol refuse sans clic (`frames_discordant`, détail « intérieur différent de la référence »), comme une infobulle ou un objet qui la recouvre.

**Règle d'âge.** `max_capture_age` (250 ms) ne s'applique qu'aux trames de décision : la dernière trame survolée au moment de la décision et la trame de l'exécuteur au moment de l'appui. La référence est la lecture elle-même : son âge est borné au départ par `max_read_age` (1,5 s, `engine.MAX_AGE`, contrôle inchangé de `_precheck`) et son lien avec chaque trame survolée est la comparaison pixel à pixel ci-dessus, pas l'âge. Une lecture sans trame de référence (`ScreenRead.reference` absent) ou dont le curseur touche la case est refusée avant tout déplacement (`parked_recheck_missing`).

**Infobulle.** `ClickSequencer.click(..., tooltip=callable)` : le contrôle est appelé sur la première trame survolée dont la case est prouvée. `runtime/screen_control.py` (`_source_tooltip`) fournit le même verdict qu'avant (`confirm_item_name`, mêmes motifs `tooltip_mismatch`, `tooltip_unreadable`, `tooltip_name_unknown`, `tooltip_name_ambiguous`, `confirmation_unavailable`, `tooltip_reader_unavailable`, même journal `verification/hover`). Si aucun cadre d'infobulle n'est encore visible (`TooltipPending`), le séquenceur attend sur de nouvelles trames **sans déplacer le pointeur**, au plus `TOOLTIP_WAIT` = 0,5 s et `TOOLTIP_FRAMES` = 6 trames (valeurs de départ, à qualifier en jeu), puis refuse (`tooltip_unreadable`). Un cadre visible mais illisible, ambigu ou nommant un autre objet refuse sans attente. Le passage séparé `_confirm_source` est supprimé.

**Politique de confirmations.** `ClickConfirmation` gagne un champ `reference` (faux par défaut) : la trame de référence ouvre la liste des confirmations (`seq` et `captured_at` de l'observation, `parked`, curseur hors de la case) sans nouvelle capture ni nouvelle lecture (`screen_reader.reference_confirmation`). La séquence passe de (survol, garée, survol) à (**référence garée**, survol, survol) : le couple (survol, garée) est remplacé par (référence, survol) et le second survol est conservé. `_decide` ne compte pas la référence comme trame distincte (`min_frames` inchangé : lecture + deux trames survolées pour l'égalité à la séquence d'origine) ; `_reference_motif` exige la référence en tête et seule, au moins deux trames survolées, la vignette garée de la cible, un curseur de référence hors de la case, des vignettes survolées égales à la cible, un voile effectif (vignette survolée différente de la vignette garée) et une vignette de référence égale à la vignette garée de la lecture. Aucun seuil ni tolérance n'est modifié ; la séquence à trois passages reste acceptée telle quelle par la politique (tests inchangés) et `ScreenPolicy.strict()` reste exigée. **Équivalence de la preuve :** l'ancienne garde bornait le survol par deux relectures pour détecter un contenu changé entre la lecture et le survol ; la comparaison directe de chaque trame survolée aux pixels de la lecture sous le voile prouve la même chose sans trame intermédiaire, et couvre en plus la pile portée d'une pose (la pile lue à la préparation est la référence).

**Après un refus.** Un refus posé après le déplacement (infobulle fausse, case changée, garde refusée, arrêt, perte de focus) laisse le pointeur sur la case, dont le contenu n'est alors plus lisible : `ClickSequencer.click` marque l'erreur `moved`, et `ScreenControl._stack` tente **un seul** regarage (`ClickSequencer.leave`, déplacement gardé par l'exécuteur, ni bouton ni touche). Un arrêt d'urgence ou une perte de focus refuse aussi ce déplacement. Après un clic émis, rien ne change : tentative consommée, garage puis lecture distincte.

**Mesures en simulation** (même scénario avant et après, `transfer_slot(1)` sur un coffre simulé, HEAD `d3b7d2c` contre cet arbre) :

| Scénario | Déplacements du pointeur | Captures | Durée |
| --- | --- | --- | --- |
| Avec confirmation par infobulle, avant | 5 | 19 | 0,69 s (horloge réelle de la source simulée) |
| Avec confirmation par infobulle, après | 1 | 10 | 0,39 s |
| Sans infobulle, avant | 3 | 13 | 0,26 s (horloge simulée) |
| Sans infobulle, après | 1 | 10 | 0,23 s |

Le garage de la preuve n'apparaît pas dans ces comptes : sur le coffre simulé, la case cliquée est vide après le transfert et la lecture n'exige pas de garage. En jeu il reste un déplacement après le clic.

**Écarts et risques à connaître.**

- Le transfert avec infobulle ne relit plus l'inventaire entre le survol et le clic (l'ancienne relecture garée après `_confirm_source` n'existe plus) : une autre case modifiée de l'extérieur pendant les quelque 100 ms du passage n'est plus détectée avant l'appui, comme pour tout transfert sans confirmation. La case cliquée reste vérifiée pixel à pixel, et la preuve distincte suspend (`effect ambiguous`, jamais de renvoi) si la somme ne s'accorde pas (essai simulé : `suspended`, `other_state`). Pour le catalogue, la comparaison au contexte de la proposition se fait toujours sur la lecture garée du début.
- Un pose d'une pile portée anonyme refuse désormais avec `frames_discordant` (et non `content_changed`) quand la pile change entre la préparation et le survol.
- Un arrêt d'urgence levé pendant le déplacement du survol rend `refused / stopped` (aucune entrée émise) au lieu de lever `Stopped`.

**À mesurer en jeu.** Le nombre réel de déplacements et la durée d'un transfert avec infobulle ; l'âge de la trame survolée au moment de la décision (infobulle lue sur la première trame, seconde trame prise ensuite) contre `max_capture_age` ; la latence d'affichage de l'infobulle à 2752×1104 (valeurs 0,5 s et 6 trames) ; l'absence de refus `stale_capture` malgré la lecture d'infobulle ; le comportement avec une grande infobulle qui masque le menu sur la trame survolée (refus comme avant) ; les transferts, fabrications, cuissons et poses aux échelles 2, 3 et 4.

### 10.78 Garde du clic en un passage et fabrication en lots : essai en jeu

Essai du 2026-12-17 autorisé par le joueur, sur `ac2d586` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), même scène que 10.76. Sous-mission `craft` 5 entonnoirs par `delegate` : **`succeeded`** en 18,7 s, aucun refus de garde (`stale_capture`, `tooltip_unreadable`, `frames_discordant` absents), aucun fichier d’arrêt.

- **Transfert avec infobulle en un passage** : décision → infobulle confirmée sur la trame survolée (0,11 s) → Maj + clic (0,38 s) → preuve garée (0,43 s), soit ≈ 0,8 s par transfert contre ≈ 1,7 s en 10.76, le pointeur n’allant qu’une fois sur la case.
- **Fabrication en lots dans Minecraft** : 40 planches avec 35 cases libres et taille inconnue → refus du lot entier (`room_insufficient`, sans clic), puis lot de 8 fabrications (32 planches) prouvé, puis 2 (8 planches) ; ensuite 5 coffres (40 planches) et 5 entonnoirs, chaque lot prouvé par la lecture exacte.
- Restent à mesurer : grande infobulle masquant le menu, regarage après un refus en jeu, autres échelles, Forge 1.20.1, serveur.

### 10.79 Reprise d’une cuisson avec le menu du four resté ouvert

Essai du 2026-12-17 autorisé par le joueur, sur `69ba5d2` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), scène de 10.76.

1. Premier `delegate` `smelt` 8 fer brut : **`blocked` `choice_unqualified`** à la phase `inspect_source`, après l’ouverture du coffre : le coffre contenait aussi 10 bûches, donc deux combustibles possibles (charbon ou bûches) et le moteur n’a pas choisi. Comportement voulu (buts sans choix seulement), défaut de la scène : en 10.76, la fabrication consommait les bûches avant la cuisson. Le but bloqué a **laissé le coffre ouvert**. L’opérateur a fermé le coffre et retiré les bûches par commande.
2. Second `delegate` `smelt` : fichier d’arrêt créé par le script d’opérateur 30 s après, pendant la cuisson ; serveur fermé, **menu du four resté ouvert** (relu `furnace`). Fichier d’arrêt attribué au script, levé par `reset-stop`.
3. Nouveau serveur, `delegate` avec `resume`, **sans aucune entrée de l’opérateur** : **`succeeded`** en 42,5 s, 4 actions (fermeture du four resté ouvert, réouverture, attente de la fin de cuisson, récupération de 8 lingots avec conservation exacte, fermeture). Aucune duplication.

Constats : la fermeture d’un menu resté ouvert au démarrage d’un but est qualifiée pour le four en vanilla solo. Un but **bloqué** en cours de route laisse le menu qu’il avait ouvert (le but suivant le ferme désormais au démarrage). Non mesurés : coffre, établi et inventaire laissés ouverts ; joueur hors de l’origine à la fermeture.

### 10.80 But bloqué qui referme son coffre

Essai du 2026-12-17 autorisé par le joueur, sur `9463618` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), scène de 10.76 sans fabrication préalable (coffre avec charbon **et** 10 bûches), aucun fichier d’arrêt.

1. Premier `delegate` `smelt` 8 fer brut, F3 masqué par l’opérateur : **`blocked` `observation_unavailable`** en 0,1 s, `actions_used` 0, aucune entrée (champs F3 `masked`). Comportement voulu : aucune fermeture tentée sans état lisible.
2. F3 affiché, second `delegate` : `actions_bound` 19 et `deadline_seconds` 224 annoncés (action réservée). **`blocked` `choice_unqualified`** à `inspect_source` (charbon ou bûches), puis `close_on_block` → `close` confirmé : `evidence.close_on_block` = `{menu: chest, status: closed}`, 2 actions, 2,4 s. Capture suivante : vue de jeu, coffre refermé, aucune entrée de l’opérateur.

Constat : la fermeture d’un menu par un but bloqué est qualifiée pour le coffre en vanilla solo. Non mesurés : établi, four et inventaire ; pile portée au blocage ; refus ou preuve manquante de la fermeture.

### 10.81 Arrêt d’urgence : compte rendu `stopped` rendu par le même serveur

Essai du 2026-12-17 autorisé par le joueur, sur `9c12f5b` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), scène de 10.76 sans bûches dans le coffre.

1. `delegate` `smelt` 8 fer brut par `mc.py json --screen`, suivi par `request_status` toutes les 5 s. Le script d’opérateur crée le fichier d’arrêt à 32,7 s, pendant l’attente de cuisson (`smelt_wait`, 7 actions faites).
2. `request_status` suivant (37,7 s) : **`blocked` `stopped`**, compte rendu complet (cuisson mémorisée). Sur le **même serveur** : `state` refusé (« Arrêt d’urgence… »), `request_status` répété et `request_cancel` rendent le même compte rendu final, `mission_status` servi. Le serveur ne se ferme qu’à la fin de son entrée (code de sortie 0) ; journal : 14 requêtes, 14 réponses, 5 événements `stop`, clôture `closed` / `stopped`.
3. Aucune entrée après l’arrêt : la capture suivante montre le menu du four encore ouvert, cuisson en cours (fermé par le but suivant ou une reprise, 10.79). Fichier d’arrêt attribué au script d’opérateur et levé par `reset-stop`.

Constat : la perte du compte rendu `stopped` (10.79) est corrigée pour le fichier d’arrêt en vanilla solo. Non mesuré : F8. La réponse « sans statut » de 10.79 était la fin du flux vue par le script d’opérateur.

### 10.82 Menu resté ouvert hors de l’origine

Essai du 2026-12-17 autorisé par le joueur, sur `3600a98` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), scène de 10.76. L’opérateur déplace le joueur par commande à 1 bloc de l’origine (puis à environ 1,4 bloc), ouvre le menu à la main, puis la manageuse délègue un `smelt` 8 fer brut. Aucun fichier d’arrêt.

| Menu ouvert hors de l’origine | Résultat | Actions | Durée |
|---|---|---|---|
| Coffre (F3 lisible autour du menu) | `leftover_menu` `chest`, `close` confirmé, puis **`blocked` `not_at_origin`** | 1 | 1,3 s |
| Four (F3 lisible autour du menu) | `leftover_menu` `furnace`, `close` confirmé, puis **`blocked` `not_at_origin`** | 1 | 1,0 s |

Captures suivantes : vue de jeu, menu fermé, position inchangée, aucun déplacement ni autre entrée. Constat : la fermeture d’un menu resté ouvert hors de l’origine est qualifiée pour le coffre et le four en vanilla solo. Non mesurés : établi, inventaire, F3 recouvert hors de l’origine, refus d’une action autre que `close` par la manageuse avant le démarrage (simulation seulement).

### 10.83 Annulation d’une cuisson : four fermé, puis reprise

Essai du 2026-12-17 autorisé par le joueur, sur `a7ecc29` : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), scène de 10.76 sans bûches dans le coffre, un seul serveur `mc.py json --screen`. Aucun fichier d’arrêt.

1. `delegate` `smelt` 8 fer brut, suivi par `request_status` toutes les 5 s.
2. `request_cancel` à 33,5 s, pendant l’attente de cuisson (`smelt_wait`, menu du four ouvert) : réponse en 1,0 s, **`cancelled`** `cancelled`, `close_on_cancel` = `{menu: furnace, status: closed}`, 8 actions au total (7 du but, une fermeture). `request_cancel` répété : même compte rendu, sans nouvelle entrée.
3. `delegate` `smelt` avec `resume` sur le même serveur : 154 s et 11 actions annoncées, **`succeeded`** `goal_reached` en 60,5 s, 3 actions (ouverture du four, récupération, fermeture), **8 lingots** produits ; inventaire relu par l’opérateur : 8 lingots, aucune duplication. La cuisson a donc continué four fermé.

Constat : la fermeture du menu à l’annulation est qualifiée pour le four en vanilla solo. Non mesurés : coffre et établi ouverts à l’annulation, pile portée.

### 10.84 Choix de variante tranché par le modèle local (buts à choix, lot 3)

Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant et après chaque essai (IDENTIQUE). Serveur `mc.py json --screen` avec `--agent-config reports/inference.local.json --profile gpu-standard` : Ollama 0.40.21, `qwen3.5:9b`, RTX 4090 partagée avec le jeu ; `choice_kinds` du profil : `variant`, `sleep_or_continue`. But `craft` d’un coffre, source avec 10 bûches de chêne et 10 d’épicéa, inventaire vide, objectif « Fabriquer un coffre en planches d’épicéa. ».

Premier essai (`5e4af26`) : `blocked` / `engine_refused` en 12,2 s, 3 actions, rien pris. Trois questions au modèle (une fausse, bûche contre bois fabriqué depuis elle, répondue « chêne » en 7,5 s avec le chargement), plan juste (épicéa), puis `transfer_exact` refusé : sans lecture pendant ≈ 9,4 s, la mémoire d’identité du coffre ouvert a expiré (`max_open_gap` 5 s) et la capacité a été retirée. Coffre refermé par `close_on_block`.

Deuxième essai (`1b653c3`, un seul vrai choix à la fois, relecture après le choix) : `succeeded` / `goal_reached` en 16,5 s, 8 actions. Une question, options planches de chêne ou d’épicéa, réponse `minecraft:spruce_planks` en 4,7 s (chargement des poids compris, génération ≈ 74 jetons/s jeu lancé contre ≈ 126 sans jeu), relecture puis replanification, prise de 10 bûches d’épicéa, 2 fabrications de planches, coffre. Inventaire relu par l’opérateur : 1 coffre et 8 bûches d’épicéa ; le chêne est resté dans la source. Le jeu est resté à 120 images/s.

Constat : le choix de variante tranché par le modèle local est qualifié en vanilla solo pour ce cas. Non mesurés : choix de plus de 5 s (fermeture et réouverture de la source), `sleep_or_continue` en jeu, `max_open_gap` réel, moddé et serveur.

### 10.85 Mesures N0 du déplacement (sans modification du moteur)

Essai du 2026-12-17 autorisé par le joueur, sur `2af09a4` (branche `deplacement`) : Minecraft Java 1.20.6 vanilla, solo (FTB), 2752×1104, échelle 4, F3 affiché, `vsync` et `maxFps` 120, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE). Script d’opérateur local (`captures/deplacement/mesure_marche.py`, ignoré) : lecteur réel (`observe_report`), touches lues dans `options.txt` (`key.forward` W physique, `key.sneak` Maj gauche), décor et téléportations par commandes de l’opérateur. Machine de mesure : Ryzen 9 7950X3D, RTX 4090 (un PC modeste n’a pas été mesuré). Conception : [deplacement.md](deplacement.md).

| Mesure | Résultat |
| --- | --- |
| Lecture complète en vue de jeu | médiane 0,157 s (max 0,179), dont 0,031 s par capture GDI (deux par lecture) ; ≈ 6 lectures/s ; la boucle occupe **81 % d’un cœur** |
| FPS du jeu (F3) pendant une boucle de lectures | 119 au repos, 119 pendant la boucle (plafond 120) : aucun effet mesurable sur cette machine |
| Portée du bloc visé de F3 | lu à 4,5, 9,5, 14,5, 17,5, 18,5 et 19,5 blocs (face avant) ; rien à 20,5 et 24,5 : portée **20** confirmée |
| Balayage (rotation continue ≈ 1,15 s, lecture en parallèle) | 6 trames, 6 sondes valides et cohérentes (sol `y = -61`) en lacet comme en tangage ; angles et bloc visé concordent sur chaque trame |
| Vitesse debout (maintien 0,1 à 1,2 s) | **4,31 blocs/s**, distance ≈ 4,31 × maintien (le délai de départ compense la glissade) ; aucune dérive latérale, `y` inchangé |
| Vitesse accroupi (0,2 à 1,6 s) | **1,30 bloc/s** (pente entre 0,8 et 1,6 s) |
| Premier mouvement lu / arrêt lu | 0,15 à 0,36 s après l’appui ; 0,39 à 0,59 s après le relâchement |
| Avance entre la dernière lecture avant le relâchement et l’arrêt | debout 0,90 (0,8 s) et **1,34 bloc** (1,2 s) ; accroupi 0,27 à 0,40 bloc |
| Accroupi vers une fosse de 3 blocs | le joueur **reste au bord** (z −5,295, bord à −5) tant que Maj est tenu ; **chute** si Maj est relâché juste après la touche d’avance (élan résiduel) ; **aucune chute** (deux essais) si Maj est relâché 0,6 s après |
| Dalle sur le trajet, debout | montée automatique : `y` −60 → −59,734 → −59,5, sans saut |
| Eau au sol | le bloc visé de F3 **traverse l’eau** (le bloc d’herbe derrière est lu) ; la section « Targeted Fluid » est repoussée **sous le bas de l’écran** par la liste d’étiquettes de `grass_block` à l’échelle 4 et 1104 px de haut |
| Type du bloc visé | lu par F3 (`minecraft:grass_block`, `stone`…) mais rendu inconnu par le lecteur, qui ne nomme que les types des stations (`F3Format.block_type`) |

Constats pour la conception :

- La lecture complète est trop lente pour surveiller une marche debout près d’un bord : 1,3 bloc parcouru entre la dernière trame lue et l’arrêt. Une lecture réduite (lignes utiles de F3) est indispensable avant la marche debout ; d’ici là, accroupi à proximité de tout bord.
- L’ordre de relâchement est une règle de sécurité : touche d’avance d’abord, attente de l’arrêt (deux lectures identiques, au moins 0,6 s mesurées ici), Maj ensuite.
- Un joueur accroupi immobilisé alors que la touche d’avance est tenue signale un bord atteint (arrêt prouvé sans chute).
- L’eau n’est pas détectée par le bloc visé ; un rayon qui la traverse marque la case comme vide, donc comme un trou à éviter (échec fermé pour l’eau au niveau du sol), mais l’eau au-dessus du sol ne serait pas vue. La ligne de fluide n’est pas fiable à l’échelle 4 en 1104 px. Question ouverte.
- La carte du terrain demande le type du bloc visé (dalle, tapis, herbe haute) : le lecteur doit rendre l’identifiant lu, pas seulement les types des stations.

### 10.86 Lecture réduite de F3 (N1 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` (lecture réduite non commitée au moment de l’essai, commitée ensuite avec ce compte rendu) : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Script d’opérateur local `captures/deplacement/mesure_suivi.py` (ignoré).

Livré : `minecraftia/screen_track.py` (bande étalonnée sur une lecture complète, lecture des seules cellules utiles, mêmes recoupements que la lecture complète, identifiant brut du bloc visé), `Win32FrameSource.grab_band` (mêmes gardes que `grab`) et `runtime/screen_tracker.py` (`ScreenTracker` : étalonnage, lecture, oubli de l’étalonnage sur toute lecture inutilisable). Aucun changement du protocole, de la configuration ni de la lecture complète.

| Mesure | Lecture complète | Lecture réduite |
| --- | --- | --- |
| Durée médiane (max) | 0,151 s | **0,011 s** (0,014) |
| Bande capturée | 2 × 2752×1104 | 2752×148 (vue horizontale, sans bloc visé) |
| Lectures utilisables | — | 50/50 à l’arrêt ; 611/611 en marche |
| Cadence en boucle | ≈ 6/s | **≈ 90/s**, 50 % d’un cœur |
| Avance entre la dernière lecture avant le relâchement et l’arrêt, debout | 0,90 à 1,34 bloc | **0,47 bloc** (identique sur trois essais : glissade du jeu seule) |
| Balayage d’≈ 1,07 s (lacet, puis tangage) | 6 sondes | **73 sondes**, toutes valides, sur le sol (`y = -61`), identifiant `minecraft:grass_block` lu |

Constats : la lecture réduite rend la surveillance d’une marche debout possible (la distance d’arrêt mesurée, 0,47 bloc, devient la marge minimale avant un bord) ; la cadence doit être plafonnée pour ne pas occuper un demi-cœur inutilement. La bande est étalonnée sur une trame sans bloc visé quand le regard est horizontal : le bloc visé n’y est alors pas suivi (champ inconnu, jamais « rien n’est visé ») ; pour sonder, l’étalonnage se fait regard vers le sol. Tests en simulation : `tests/test_screen_track.py`, `BandCaptureTests` de `tests/test_screen_source.py`.

### 10.87 Marche continue surveillée (N2 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Script d’opérateur local `captures/deplacement/essai_marche.py` (ignoré) ; moniteur de relâchement de session actif.

Livré : `minecraftia/screen_walk.py` (mode par tronçon sur la carte, surveillance à chaque lecture réduite, constat d’arrêt, preuve), `ScreenInputs.hold_during` (maintien surveillé : garde et arrêt d’urgence à chaque tour, relâchement de tout après échec, échéance du moniteur armée) et `runtime/screen_walk.py` (`ScreenWalker` : touches `key.forward` et `key.sneak` lues dans `options.txt`, accroupissement pressé d’abord et relâché seulement après l’arrêt constaté, carte du terrain enrichie à chaque lecture). `walk` n’est pas encore exposé au moteur.

| Essai | Résultat |
| --- | --- |
| Ligne droite debout, 6 blocs, regard à 35° vers le sol (3 essais après étalonnage) | **prouvé** 3/3, arrivée à **0,04 bloc** de la cible, ≈ 130 lectures par tronçon, aucune inutilisable |
| Contre un mur (debout) | **arrêté** `path_blocked`, position inchangée en hauteur, prouvé par lecture complète |
| Vers une fosse, accroupi (2 essais) | **arrêté au bord** `path_blocked`, 0,297 bloc au-delà du bord, **aucune chute** |
| Ligne droite accroupi, 3 blocs | **prouvé**, 0,07 bloc d’écart |
| Carte remplie pendant les marches | cases du trajet `walkable` ; aucune case douteuse |

Mesures en jeu reprises dans `WalkCalibration` : glissade debout **0,255 bloc** (dernière lecture avant le relâchement → arrêt constaté, identique sur 6 essais ; la valeur 0,47 de 10.86 incluait la latence d’un fil de lecture séparé), accroupi **0,074**. Constat corrigé pendant l’essai : la fin de glissade est lente (moins de 0,002 bloc entre deux lectures à 90/s) ; l’arrêt est désormais constaté sur une fenêtre de 0,15 s. Borne `move_max_seconds` portée à 12 s (un tronçon accroupi de 7 blocs en demande ≈ 9). Tests en simulation : `tests/test_screen_walk.py`.

### 10.88 Tronçon de marche par le moteur (`walk_segment`, N2 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Script d’opérateur local `captures/deplacement/essai_moteur.py` (ignoré) : `Engine.propose("walk_segment", {"to": [x, z]}, …, internal=True)` sur `build_screen_control` avec la configuration de qualification, départ à l’origine, regard initial tourné de 90° par rapport au premier tronçon.

Livré : capacité **interne** `walk_segment` (comme `craft` : jamais au catalogue de la manageuse, protocole v1 inchangé ; `walk ms` du catalogue reste non qualifié au backend écran). Moteur : préconditions (vue de jeu, longueur 0,4 à 12 blocs, arrivée dans la zone avec 0,5 de marge, de nuit vers le lit) et vérification de l’effet indépendante du backend (`verify_walk` : même hauteur, avance entre 0 et l’arrivée + 0,35, écart latéral ≤ 0,5). Backend écran : mode choisi sur la carte (**accroupi sur terrain inconnu**, refus `route_unsupported` sur un trou ou un obstacle connu), regard tourné vers l’arrivée et baissé de 35° par `look_by` (sondes du sol devant le joueur), marche par `ScreenWalker`, preuve par `effect_proven`. Les sessions `screen-session`, `json --screen` et `mcp --screen` l’offrent aux sous-missions (`INTERNAL_QUALIFIED`) ; aucun but ne le propose encore (N3).

| Tronçon (2 passes identiques) | Résultat |
| --- | --- |
| Origine → nord, terrain inconnu, regard tourné de 90° | accroupi ; **arrêt contre le coffre** déclaré sur le trajet (`path_blocked`), effet confirmé, coffre appris comme obstacle |
| Retour sur le sol sondé à l’aller | **debout** (terrain connu), arrivée prouvée |
| Ouest, puis nord vers un mur | accroupi ; arrêt contre un bloc du monde en `z = 12` (`path_blocked`), confirmé |
| Retours vers l’origine | accroupi, arrivées prouvées ; une lecture isolée illisible tolérée |
| Est, fosse inconnue | accroupi ; **arrêt au bord sans chute**, confirmé |
| Est, fosse désormais connue | **refus sans entrée** `hole_on_path` |

Défauts trouvés et corrigés pendant l’essai : (1) au bord d’une fosse, la position est retenue alors que l’élan persiste : relâcher Maj dès l’immobilité lue (0,15 s) a fait **tomber** le joueur dans la fosse — effet classé incertain par le moteur, aucune confirmation ; correctif : Maj tenu au moins **0,6 s** après l’avance (valeur sûre de N0), aucune chute ensuite (2/2) ; (2) un joueur collé à un coffre chevauche sa case : une case occupée au départ dont le tronçon s’éloigne n’entre plus dans le contrôle du trajet ; (3) une lecture réduite isolée illisible arrêtait la marche : jusqu’à 0,2 s sans lecture utilisable est toléré ; (4) le moteur exige un bloc visé lisible : regard initial vers le sol. Tests en simulation : `tests/test_walk_segment.py`, `tests/test_screen_walk.py`.

### 10.89 Approche d’une station par le but (N3 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Script d’opérateur local `captures/deplacement/essai_station.py` (ignoré) : `Engine` + `ScreenGoalEnv` + `GoalRun.station(coffre déclaré)`, après un premier tronçon d’éloignement depuis l’origine.

Livré : `minecraftia/approach.py` (`approach_column` : colonne d’arrivée sur la ligne vers la station, à 3 blocs horizontaux de son centre et à portée de visée, étape intermédiaire au-delà de 12 blocs) ; dans `goals.GoalRun.station`, hors de portée et si l’environnement offre `walk_segment` (`ScreenGoalEnv.walk_offered`), un tronçon remplace l’ancien `navigate` ; un tronçon confirmé qui avance de moins de 0,3 bloc arrête le but `path_blocked` (aucun contournement) ; un tronçon refusé donne `not_in_position` (`needed: walk_segment`). Sans `walk_segment` (simulation, Forge), le pas `navigate` d’origine est conservé. Protocole v1 inchangé.

| Essai | Résultat |
| --- | --- |
| Éloignement de 7 blocs vers le sud-ouest, puis `station(coffre)` | **ouvert** : `walk_segment` → `target` → `open`, tous confirmés, 11,3 s ; fermeture confirmée |
| Éloignement de 6,4 blocs vers le sud-est, puis `station(coffre)` | **ouvert** : mêmes trois pas confirmés, 11,5 s ; fermeture confirmée |
| Éloignement vers le nord-est | le tronçon d’éloignement **monte sur un bloc non plein** (hauteur lue −59,4375 : 0,5625 bloc, celle d’un lit) : arrêt `y_changed`, effet **incertain**, aucune autre entrée ; le but refuse ensuite (attente à réconcilier) |

Limite constatée : la marche automatique du jeu franchit les blocs de moins d’un demi-bloc et plus (lit, dalle) ; sur terrain inconnu la surveillance de `y` arrête alors le tronçon en incertain. Le contournement et les montées prévues restent à faire (plus court chemin sur la carte, DP2). Tests en simulation : `tests/test_approach.py`.

### 10.90 Contournement d’un obstacle par itinéraire sur la carte (DP2 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Script d’opérateur local `captures/deplacement/essai_route.py` (ignoré) : mur de pierre de 7 blocs de large et 2 de haut posé entre le départ (8 blocs au sud) et le coffre déclaré, puis `GoalRun.station(coffre)` deux fois sur la même session (même carte).

Livré : `minecraftia/route.py` (`next_column` : A* sur les colonnes à la hauteur des pieds, trous et obstacles connus évités, colonnes inconnues permises à coût 1,5, pas de coin coupé, arrivées limitées à la zone ; seul le prochain tronçon dégagé le plus lointain est rendu, la carte est relue et l’itinéraire recalculé après chaque tronçon). `GoalRun.station` l’utilise quand l’environnement expose une carte (`ScreenGoalEnv.terrain`) ; un tronçon sans avance est toléré une fois (obstacle appris, nouvel itinéraire), deux fois de suite arrêtent `path_blocked`. `screen_walk.swept_columns` est partagé avec `choose_mode`.

| Passe | Résultat |
| --- | --- |
| Mur inconnu | **ouvert** : 10 tronçons (4 arrêts contre le mur, appris en marchant), contournement par l’ouest, puis `target` et `open` confirmés ; 47 s ; fermeture confirmée |
| Même carte, mur connu à l’ouest | **ouvert** : 8 tronçons, contournement par l’est (partie du mur encore inconnue : 3 arrêts), 38 s ; fermeture confirmée |

Aucun effet incertain, aucune chute ; tous les tronçons accroupis (terrain inconnu au-delà de l’arrivée). Limite constatée : un arrêt contre le mur n’apprend que la case visée devant le joueur, d’où un contournement case par case (deux tronçons par colonne du mur). Piste : balayage du regard à l’arrêt pour apprendre plusieurs cases d’un coup. Tests en simulation : `tests/test_route.py`.

### 10.91 Balayage du regard à l’arrêt contre un obstacle (DP2 du déplacement)

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : mêmes conditions et même mur que 10.90 (monde restauré avant et après, IDENTIQUE), script local `captures/deplacement/essai_route.py`.

Livré : après un tronçon arrêté `path_blocked`, `ScreenControl._sweep` tourne le regard de part et d’autre du tronçon (`SWEEP_OFFSETS` : ±30°, ±55°, ±80°, tangage 12°) par `look_by`, fait une lecture réduite par direction et intègre la sonde à la carte. Aucune touche de marche ; un regard non prouvé ou une lecture illisible arrête le balayage sans erreur (la marche est déjà jugée) ; un arrêt d’urgence ou une perte de focus remonte.

| Passe | Sans balayage (10.90) | Avec balayage |
| --- | --- | --- |
| Mur inconnu | 10 tronçons, 4 heurts, 47 s | **6 tronçons, 2 heurts, 40 s** (deux balayages de 4,7 s, 28 cases chacun) |
| Même carte | 8 tronçons, 3 heurts, 38 s | **3 tronçons, aucun heurt, 17 s** |

Variante mesurée puis écartée : dix directions plus rasantes (jusqu’à ±86°) apprennent 66 à 94 cases par balayage mais pas moins de heurts, pour 7,2 s par balayage (45 s au total). Collé à une paroi, un rayon rasant passe devant les cases du mur et ne les touche qu’au loin ; la résolution du balayage reste d’environ une case sur deux le long du mur.

**Défaut du classifieur d’interface trouvé et corrigé** : face à une paroi de pierre qui remplit la vue, un motif de la texture était pris pour un bouton de menu (« écran inconnu ») et le moteur refusait toute action en pleine vue de jeu. Tout écran du jeu libère la souris : des boutons non classés avec le curseur système masqué sont désormais lus comme la vue de jeu (`screen_menus._read_without_slots`, confiance 0,7) ; avec le curseur visible, l’écran reste inconnu. Les écrans reconnus (pause, mort, lit, chat) ne changent pas. Tests en simulation : `tests/test_walk_segment.py` (`SweepTests`), `tests/test_screen_menus.py`.

### 10.92 Marche d’un bloc : montée par saut et descente (`step_segment`)

Essais du 2026-12-17 autorisés par le joueur, code de la branche `deplacement` : mêmes conditions que 10.85 (vanilla 1.20.6, solo, FTB, 2752×1104, échelle 4, monde restauré avant et après, IDENTIQUE). Scripts locaux `captures/deplacement/mesure_saut.py` et `essai_bloc.py` (ignorés).

**Mesures** (marche d’un bloc vers la colonne voisine, départ au centre, debout) :

| Geste | Résultat |
| --- | --- |
| Montée : avance et saut pressés ensemble, saut relâché à 0,5 bloc de hauteur, avance relâchée à l’atterrissage | atterrissage lu à 0,85 bloc d’avance (0,40 s), arrêt à **1,21** (0,21 au-delà du centre visé) : **5/5 identiques** ; sommet du saut 1,25 |
| Descente, avance tenue jusqu’à l’atterrissage | arrêt à 1,93 : l’élan en l’air emporte le joueur **une colonne trop loin** (2/2) |
| Descente, avance relâchée à 0,55 (lue 0,63) | chute, arrêt à **0,89** (2/2) ; relâchée à 0,65 ou 0,75 (lue 0,83) : arrêt à 1,25 (4/4) |

Règle retenue : descente relâchée 0,2 bloc avant le point de chute (bord de la colonne de départ + demi-largeur du corps) ; la glissade au sol porte le joueur au-delà du bord à faible vitesse.

Livré : capacité **interne** `step_segment` (`to : [x, y, z]`, pieds à l’arrivée ; colonne voisine de côté, un bloc plus haut ou plus bas ; protocole v1 inchangé). Moteur : `plan_step_segment` (pieds à une hauteur entière, zone, nuit) et `verify_step` (pieds à la hauteur d’arrivée dans la colonne visée, ou à la hauteur de départ sans avoir quitté la colonne de départ). Surveillance pure `StepMonitor` et preuve `prove_step` ; `ScreenWalker.step` (touche `key.jump` lue dans `options.txt`) ; `ScreenControl._step`. Itinéraire : `route.next_move`, A* sur les cases des pieds — montée si le bloc de la marche est connu plein, descente seulement vers une colonne connue praticable un bloc plus bas (jamais une chute dans l’inconnu). Le but `station` l’emploie si le backend offre `step_segment`.

| Essai par `GoalRun.station(coffre)` | Résultat (2 passes, même carte) |
| --- | --- |
| Bande d’un bloc de haut (3 de profondeur) entre le départ et le coffre | **ouvert** : arrêt accroupi contre la marche, balayage, **montée prouvée** (arrivée à 0,19 du centre), coffre visé depuis le haut ; 23 s puis 14 s |
| Départ sur un plateau d’un bloc, coffre hors de portée | **ouvert** : arrêt accroupi au bord, balayage, **descente prouvée** (arrivée à 0,01 du centre), tronçon puis visée ; 19 s, deux fois |

**Défaut de la carte trouvé et corrigé** : arrêté accroupi au bord, le corps chevauche deux colonnes et la marche marquait le sol des deux comme plein, alors qu’une seule porte le joueur (la colonne au-dessus du vide passait pour praticable ; seul le mode accroupi a évité la chute). Le sol n’est plus déduit de la marche que si le corps ne couvre qu’une colonne. Tests en simulation : `tests/test_step_segment.py`, `tests/test_terrain.py`.

### 10.93 Sous-missions de bout en bout avec déplacement

Essai du 2026-12-17 autorisé par le joueur, code de la branche `deplacement` : Minecraft Java 1.20.6 vanilla, solo, FTB, 2752×1104, échelle 4, F3 affiché, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE). Configuration locale (ignorée) : coffre source à portée de l’origine ; établi à environ 7 blocs, **derrière un mur de pierre de deux blocs de haut** posé par commande ; four à environ 7 blocs de l’autre côté ; coffre de dépôt à environ 7 blocs. Manageuse : script d’opérateur sur `mc.py json --screen` (même circuit que 10.76), deux `delegate` avec `criteria.goal`, sans aucune indication de trajet.

**Défauts trouvés en jeu et corrigés** :

1. **Station à portée mais masquée** : l’itinéraire passait par le mur, inconnu de la carte ; le tronçon s’arrêtait contre lui, puis la visée de l’établi était refusée (`target_obstructed`, un autre bloc visé). Correction : le refus `target_obstructed` inscrit le bloc visé par F3 comme plein sur la carte ; le but reprend l’approche quand la carte montre un bloc plein entre l’œil et la station (`route.visible`), et l’itinéraire ne s’arrête qu’à une colonne d’où la station est visible.
2. **Demi-bloc sur le trajet** : le joueur monte de 0,5625 bloc sur un lit du monde (franchi par le jeu sans saut), le tronçon était déclaré incertain (`y_changed`) et la sous-mission arrêtée. Correction : sur un même plancher, la surveillance, la preuve du tronçon (`prove_segment`), l’effet du moteur (`verify_walk`) et l’itinéraire acceptent un demi-bloc jusqu’à 0,6 bloc (`terrain.same_floor`) ; une chute ou une montée d’un bloc arrête toujours le tronçon. Depuis un demi-bloc, l’itinéraire ne propose que des tronçons (pas de marche d’un bloc).

Une attente restée incertaine (défaut 2) a été abandonnée par `mc.py abandon` dans la mémoire d’essai (copie locale, ignorée).

Résultat de l’essai final :

| Sous-mission | Résultat |
| --- | --- |
| Fabriquer 5 entonnoirs (coffre source, établi derrière le mur) | **`succeeded`**, 5 entonnoirs, 14 actions, 30,6 s : coffre, tronçon, visée refusée par le mur (appris), second tronçon autour du mur, visée, trois fabrications en lots |
| Cuire 8 fer brut, dépôt dans le coffre éloigné | **`succeeded`**, 8 lingots déposés, 17 actions, 122,9 s (80 s de cuisson attendues par lectures sans entrée) : retour au coffre source, tronçon vers le four par-dessus le lit, cuisson, tronçon vers le coffre de dépôt, dépôt |

Constats :

- Les sous-missions sans choix enchaînent stations éloignées et déplacement sans aide de la manageuse ; le premier passage découvre le mur, la carte le garde pour la suite de la session.
- La première visée bute encore sur un mur inconnu : la carte n’apprend un obstacle qu’en le heurtant ou en le visant.
- Non mesurés : manageuse MCP réelle avec agent local sur cette scène, sommeil en cours de mission, départ hors de l’origine, dalle (seul le lit a été franchi).

### 10.94 Écriture de l’heure dans `level.dat` en solo

Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE). Lecture seule de `saves/<monde>/level.dat` (NBT compressé, champs `DayTime` et `Time`) par un script d’opérateur, jeu en premier plan.

| Moment | `DayTime` lu | Écriture du fichier |
| --- | --- | --- |
| Avant ouverture du monde | 1643 | ancienne |
| Monde ouvert | 1643 | à l’ouverture |
| 3 s après `/time set 5000` | 1643 (inchangé) | aucune |
| Pause (Échap) | 5079 | dans la seconde de la pause |
| Après `/time set 9000`, puis `/save-all` (refusé en solo) | 5079 | aucune |
| Pause | 9368 | dans la seconde ; inchangé 5 s plus tard |
| Reprise 20 s, puis pause | 9791 (+423 ticks pour ≈ 21 s) | dans la seconde ; inchangé 5 s plus tard |

Constat : en solo, la mise en pause enregistre le monde et `DayTime` dans la seconde, puis le temps du jeu reste figé tant que le menu de pause est ouvert : lu pendant la pause, `DayTime` est l’heure exacte du moment. Une commande ne déclenche aucune écriture. Il n’est donc pas nécessaire de quitter et relancer la partie : une pause, la lecture du fichier et la reprise suffisent. Non mesurés : autres versions, moddé, sauvegarde automatique, grande sauvegarde (temps d’écriture).

### 10.95 Heure lue au démarrage d’un but et nuit réglée par la mission

Minecraft 1.20.6 vanilla en solo (FTB), monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE). Manageuse simulée par un script d’opérateur sur `mc.py json --screen` avec `pause_stops_time: true` ; mémoire du monde sans heure enregistrée. But : coffre en chêne (10 bûches dans le coffre source, établi voisin), sans modèle local.

| Essai | Heure posée | Préférence `night` | Pas `day_sync` | Choix de nuit | Résultat |
|---|---|---|---|---|---|
| 1 | `/time set 1000` ≈ 30 s avant | absente | `synced`, tick 1659 ±10, `paused` faux | aucun (fin avant la nuit) | `succeeded`, 9 actions, 13,2 s |
| 2 | `/time set 12300` ≈ 26 s avant, plus de 2 min après l’essai 1 | `continue` | `synced`, tick 12868 ±10, nuit | `continue`, `by: mission_preference`, 0 s | `succeeded`, 9 actions, 13,1 s |

Constat : la pause, la lecture de `level.dat` et la reprise se font avant toute ouverture de menu, et la partie reprend sans pause restée ouverte. Dans l’essai 2, la base enregistrée par l’essai 1 avait expiré (reprise bornée à environ 2 min) : l’heure a été relue et vaut bien celle posée par la commande. La préférence de mission règle la nuit sans question. Non mesurés : `night` à `ask` et `sleep` en jeu, serveur, moddé, `pause_left_open` réel.

### 10.96 Casser une bûche à main nue puis ramasser (premier essai en jeu de `break_block` et `collect_drops`)

Minecraft Java 1.20.6 vanilla, solo, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE), `main` à `1aadaf9`. Préparation par commandes d’opérateur : inventaire vidé, jour, bûche de chêne posée à 2 blocs au nord du point de départ, F3 affiché. Configuration de test : clé `breaking` (`#minecraft:logs`, rayon 6). Touche Attaquer effective : clic gauche (lue dans `options.txt`).

| Essai | Situation | Résultat |
| --- | --- | --- |
| 1 | `mission_execute` `break_block` avec `collect`, F3 masqué | Refus `masked` avant toute entrée. |
| 2 | Idem, F3 affiché, `require_drop` vrai, main vide | Refus `held_item_unknown`, aucune entrée : les tags ne disent pas qu’une bûche se récupère à main nue (`requires_tool` inconnu, voir QB3b). |
| 3 | `require_drop: false` (configuration de test) | Bloc cassé (`broken`, `target_changed`) en **3,0 s mesurées** (temps vanilla à main nue), 197 lectures de F3, appui relâché, délai par défaut (`timing_source: default`). Ramassage enchaîné **non lancé** : `expected_drop` vide, donc « aucun objet attendu ». |
| 4 | But `collect_drops` délégué seul à la position du bloc | `blocked` `drops_missing` après 14 s : la bûche était **déjà dans l’inventaire** avant le but (ramassée automatiquement, le bloc étant à portée de ramassage), donc aucun gain mesuré. Le joueur s’est approché (marche bornée), inventaire lu en entier avant et après (36 cases). |

Constats : (a) l’objet obtenu à main nue n’est pas déductible des tags pour les blocs sans palier (bûche, terre, pierre) : à apprendre par observation ou à trancher (QB3b) ; (b) un objet attendu inconnu ne doit pas empêcher le ramassage enchaîné ; (c) la référence d’inventaire d’un ramassage enchaîné doit être prise **avant** le cassage : un objet ramassé pendant l’appui est sinon invisible pour la preuve ; (d) la mesure de 3,0 s est la première durée apprise réelle.

### 10.97 Bûche après les corrections : ramassage enchaîné lancé, objet hors de portée

Minecraft Java 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE), `main` à `5d9440c`. Même préparation qu’en 10.96 (bûche à 2 blocs au nord, main vide, F3 affiché).

| Essai | Situation | Résultat |
| --- | --- | --- |
| 1 | `break_block` avec `collect`, `require_drop: false` | Référence d’inventaire complète lue avant l’appui (vide). Bloc cassé en **3,02 s**, durée issue du temps appris en 10.96 (`timing_source: learned`), 208 lectures F3, `break.drop: unknown`. Ramassage **enchaîné lancé** (`+collect`) : marche bornée jusqu’à la colonne voisine (pieds à 0,95 bloc du centre du bloc cassé, jugée dans la boîte de ramassage de 1,3), 4 lectures complètes en 2,5 s : `blocked` `drops_missing`, rien appris. La capture montre la bûche au sol environ un bloc plus loin (case du bloc suivant), hors de portée réelle. |
| 2 | Nouvelle bûche, `require_drop: true` | Refus `drop_unknown` sans entrée, avec la raison attendue (premier cassage d’apprentissage avec `require_drop: false`). |

Constats : les corrections 1 à 3 de 10.96 fonctionnent (référence avant l’appui, ramassage enchaîné sans objet attendu, refus distinct) ; le modèle « objet au repos au centre du bloc » est faux : l’objet a roulé d’environ un bloc. Le ramassage doit aller **dans** la colonne du bloc cassé (vide prouvée par le cassage) et, sans gain, chercher plus loin de façon bornée (ou viser une observation de l’objet), avant de conclure `drops_missing`.

### 10.98 Bûche ramassée pendant l’appui : effet jugé incertain

Minecraft Java 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE), `main` à `7a59613` (colonne du bloc cassé et recherche bornée). Même préparation qu’en 10.96, `require_drop: false`, `collect`.

| Essai | Résultat |
| --- | --- |
| 1 | Bloc cassé (`broken`, `target_changed`) en 3,02 s (temps appris), 233 lectures F3, appui relâché. La bûche a roulé **vers** le joueur et a été ramassée pendant l’appui (elle est dans la main, case 1). La réponse globale est pourtant `uncertain` `effect_unverified` : « Champs non validés (unreadable) : empty_hands » — la lecture de confirmation générique exige une main lisible, illisible au moment du ramassage. Ramassage enchaîné non lancé (`break_not_confirmed`), rien appris. `request_reconcile` dans un nouveau processus : effet confirmé, attente levée ; la lecture suivante donne `empty_hands: false`. |

Constat : la confirmation de `break_block` ne doit pas dépendre de `empty_hands` (un ramassage pendant l’appui change la main) ; le champ `break` prouvé suffit. Le ramassage enchaîné et l’apprentissage de l’objet obtenu restent à voir en jeu.

### 10.99 Bûche cassée, ramassée et apprise

Minecraft Java 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE), `main` à `b4afd33` (relecture bornée de la main illisible à la confirmation du cassage). Même préparation qu’en 10.96, `collect`.

| Essai | Résultat |
| --- | --- |
| 1 (`require_drop: false`) | Bloc cassé en 3,03 s (temps appris), 209 lectures F3, appui relâché ; effet **confirmé** (`drop: unknown`). Ramassage enchaîné lancé : référence complète vide lue avant l’appui, mode colonne (un déplacement vers la colonne du bloc), une attente de 1 s, preuve complète finale : gain 1 `oak_log`, `succeeded` `drops_collected`, 14 s de bout en bout. |
| 2 (`require_drop: true`) | Cassage accepté sans refus : `drop: expected`, `expected_drop: minecraft:oak_log` (appris à l’essai 1). Cassé en 3,33 s, effet confirmé, ramassage enchaîné `succeeded` `drops_collected`, gain 1 `oak_log`. |

Constat : le cycle casser → ramasser → apprendre est vérifié en jeu sur la bûche à main nue. Non observé ici : le nombre de relectures de la main (non journalisé), la recherche dans les colonnes voisines (l’objet était dans la colonne du bloc).

### 10.100 Poser une bûche : objet tenu illisible en vue de jeu

Minecraft Java 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE), `main` à `2bb727a`, configuration de 10.99 plus `placing {blocks [minecraft:oak_log], radius 6}`. 4 bûches de chêne en case 0 (choisie), case cible au sol libre à 2,5 blocs.

| Essai | Résultat |
| --- | --- |
| 1 | `place_block` refusé **sans entrée** `held_unknown` (« L'objet tenu ou sa quantité n'est pas lu »). Diagnostic en lecture seule : case choisie lue (0), quantité lue (4), objet illisible : « texel non uniforme hors zones neutralisées ». |

Constat : en vue de jeu, le fond de la barre rapide est translucide sur le monde ; l'icône d'un bloc (cube 3D) n'est reconnue que par une empreinte exacte apprise sur le fond gris uni des menus, qui ne peut pas correspondre. Le refus est sûr (rien n'est émis) mais toute pose est bloquée tant que l'objet tenu n'est pas identifiable en vue de jeu. Pose accroupie non essayée (même blocage).

### 10.101 Procédure d’essai en jeu du déplacement sur terrain naturel (à jouer sur `main`)

Procédure rédigée le 2026-12-18 par le chantier « Déplacement sur relief et recherche de ressources », adaptée le même jour aux décisions du joueur (monde naturel en Facile, rayon de zone jusqu’à 64, chute bornée à 3 blocs, `start_anywhere` validé). **Rien n’a encore été essayé en jeu**, tout est prouvé en simulation seulement ([déplacement](deplacement.md#terrain-naturel--relief-obstacles-et-dangers-2026-12-18-simulation), [recherche](deplacement.md#recherche-dune-ressource--but-find-2026-12-18-simulation)). Chaque série d’entrées reste soumise à l’accord du joueur (N12).

**Monde.** Le monde plat `MinecraftIA-Qualification` ne permet ni pente, ni chute, ni arbre, ni mare. Décision du joueur : un **seul nouveau monde naturel, en Facile, à graine fixe**, figé avec sa copie de référence et restauré avant chaque essai comme le monde plat ; il sert aux essais de relief et de survie, préparé le 2026-12-18 : `MinecraftIA-Qualification-Nature` ([monde de qualification naturel](monde-qualification.md#monde-de-qualification-naturel)), point d’apparition sur une berge de rivière avec sapins et gradins. La procédure est écrite sans l’avoir vu : les coordonnées sont à relever à la préparation (F3, bloc des pieds ou bloc visé) et à garder dans `config.local.json` et les comptes rendus, jamais dans le dépôt.

**Sites à repérer lors de la préparation**, tous dans la zone de l’essai (rayon ≤ 64 autour de l’origine choisie) ; un élément que le terrain n’offre pas peut être posé une fois pendant la préparation, avant de figer la copie de référence :

| Site | Contenu attendu | Coordonnées |
| --- | --- | --- |
| O | Origine de la session : sol plat dégagé, de jour | à relever |
| S | Escalier naturel : 3 marches montantes d’un bloc, un palier, puis une descente ; coffre déclaré au bas | à relever |
| C2, C3, C4 | Rebords à pic de 2, 3 et 4 blocs, sol plein et dégagé en bas | à relever |
| D | Rangée de dalles basses, rangée de dalles hautes, une dalle basse isolée pour un départ | à relever |
| T | Tapis et lit sur un trajet plat | à relever |
| H | Bande de blocs de magma avec une brèche ; un cactus et un buisson de baies près d’un trajet | à relever |
| F | Haie de feuilles à hauteur du corps ; sol de feuilles praticable (canopée basse) | à relever |
| N | Passage étroit (un bloc) ou porte fermée | à relever |
| L | Point à 40 blocs ou plus de O, relief entre les deux | à relever |
| A1 | Arbre visible depuis O | à relever |
| A2 | Arbre caché derrière un relief depuis son point de départ | à relever |
| P | Affleurement de pierre à moins de 10 blocs d’un point de départ | à relever |
| W | Mare ou rivière à moins de 10 blocs d’un point de départ | à relever |

**Configuration.** Zone de rayon jusqu’à 64 (`radius`, boîte `base_min`/`base_max` assez large), stations déclarées (coffre de S, lit pour l’essai de nuit), `start_anywhere: true` pour les essais 10 et suivants si le départ n’est pas O. Monde en Facile : faire les essais **de jour** et noter tout monstre proche ; une poussée par une entité fausse la surveillance (arrêt et réconciliation attendus, pas une erreur du moteur).

Référence : Minecraft Java 1.20.6 vanilla, solo, instance FTB ; noter le commit de `main`, la graine, la configuration et, pour chaque essai, le résultat, les motifs et les durées. Monde restauré avant et après (comparaison à la copie de référence), fichier d’arrêt non créé à la fin.

| # | Essai | Attendu |
| --- | --- | --- |
| 1 | S : montée des 3 marches, palier, descente vers le coffre déclaré (but `station`), deux passes (la seconde avec la carte apprise) | `step_segment` enchaînés, chaque marche prouvée, coffre ouvert ; seconde passe sans heurt |
| 2 | C2 et C3 : 4 descentes chacun, position finale relevée | Arrivée dans la colonne visée (mesurer la dérive horizontale, `drop_lead` 0,2), aucun dégât de chute |
| 3 | C4 | Refus `drop_too_high` **sans entrée** (ou `no_route` si l’itinéraire seul est demandé) |
| 4 | Descente vers une colonne jamais sondée | Refus `drop_unproven` sans entrée, ou `no_route` |
| 5 | D : dalles basses en travers ; dalles hautes ; départ posé sur la dalle isolée | Basses : traversée accroupie sans détour ; hautes : `path_blocked` puis repli borné ; départ : marche accroupie |
| 6 | T | Marche debout conservée, `y` sur le même plancher |
| 7 | H : trajet qui longe le magma, le cactus et le buisson | Contournement sans y poser le pied ; tronçon forcé à travers refusé `hazard_on_path` |
| 8 | F | Haie contournée, sol de feuilles parcouru ; relever si un rayon F3 traverse les feuilles (contradictions sur la carte) |
| 9 | N : heurts répétés | `path_blocked` après au plus 5 écarts, dernière position, `approach_moves` et `approach_setbacks` dans l’évidence, aucune boucle |
| 10 | O vers L avec relief (rayon de zone ≥ distance) | Durée totale, temps de calcul de l’itinéraire |
| 11 | `start_anywhere: true`, démarrage à quelques blocs de O ; au bord de la boîte ; clé absente | Accepté ; refusé hors zone ; clé absente : `not_at_origin` inchangé |
| 12 | `find tree` depuis O (A1 visible) | `found` en un seul `scan_area`, identifiant de bûche, distance cohérente |
| 13 | `find stone` près de P | `found` (bande `ground`) |
| 14 | `find water` près de W | Relever si la ligne « Targeted Fluid » est à l’écran (échelle d’interface, résolution) ; sinon `not_found` **sans faux positif** |
| 15 | `find tree` vers A2 | `found` après au moins un pas d’exploration, carte mise à jour |
| 16 | `find minecraft:diamond_ore`, `radius` 4 | `not_found` avec une couverture plausible |
| 17 | `find tree` avec `radius` 64 (zone de rayon 64) | Rayon non réduit (`radius_clamped` absent) ; durée et nombre de pas relevés, budget respecté |
| 18 | F8 et perte de focus pendant un balayage | Arrêt propre, entrées relâchées, `stopped` ou `focus_lost` |
| 19 | De nuit (lit déclaré), `find` | Balayage permis ; un pas qui éloigne du lit refusé, `no_route` ; interrompre si des monstres approchent |
| 20 | Mesures | Durée réelle d’un regard (`LOOK_SECONDS` estimé 0,8 s), fiabilité de la lecture réduite après chaque regard |

Puis, si le joueur l’accorde : la même série sur Forge 1.20.1 et sur un serveur (latence, autres joueurs, `reducedDebugInfo` : aucune marche).

### 10.102 Procédure à jouer sur `main` : outils, blocs de début de partie et récolte d’un arbre

**Jouée le 2026-12-18** (toutes les étapes ; 9 à 11 rejouées le même jour après l'abandon de l'attente par le joueur et la correction de la lecture de `Mem:`, voir les résultats) après la fusion du chantier « Casser, outils et récolte » (2026-12-18). Niveau de preuve actuel : simulation seulement. Conception : [casser](monde-casser.md), [récolter](monde-recolter.md), [barre rapide](monde-barre-rapide.md), [ramasser](monde-ramasser.md).

**Cadre.** Minecraft Java 1.20.6 vanilla, solo, instance FTB vanilla, monde `MinecraftIA-Qualification` restauré avant et après chaque série (comparaison IDENTIQUE), F3 affiché, fichier d’arrêt surveillé, F8 à portée. Avec l’accord du joueur pour la mission : préparation par commandes d’opérateur, comme en 10.96 (inventaire vidé, jour, blocs posés à 2 ou 3 blocs du point de départ ; le monde étant plat, l’arbre des étapes 10 et 11 est construit par commandes : tronc de bûches et quelques feuilles). Configuration de test, clé `breaking` : `blocks` = `#minecraft:logs`, `#minecraft:leaves`, `minecraft:dirt`, `minecraft:grass_block`, `minecraft:sand`, `minecraft:gravel`, `minecraft:stone`, `minecraft:coal_ore`, `minecraft:iron_ore` ; `radius` 6 ; `require_drop` selon l’étape. Relever pour chaque étape : réponse complète (champ `break`, `collect`, compte rendu du but), durée, journal de session, et l’état de la mémoire (`break_times`, `drop_outcomes`).

**Dépendance.** L’objet tenu doit être lu en vue de jeu (`hotbar.main_hand`) : identification par le dessin de l’icône livrée par le chantier « Pose » (10.100). Si la main reste illisible (`held_item_unknown`), noter le cas et passer par `require_drop: false` ; ce n’est pas un défaut du cassage.

| Étape | Situation | Attendu (simulation) | Mesures liées |
| --- | --- | --- | --- |
| 1 | Pioche en bois dans l’inventaire principal (pas dans la barre), pierre visée ; `hold_item {for_block: minecraft:stone}` | Menu d’inventaire ouvert, lu, pioche posée dans la barre, menu refermé, case choisie ; puis `break_block` accepté sans rien d’appris (tags : bonne famille) | Ouverture et fermeture prouvées |
| 2 | `break_block` pierre avec `collect`, pioche en bois en main | `broken`, temps appris pour (1.20.6, stone, wooden_pickaxe), ramassage enchaîné, gain `cobblestone` **appris** ; `expected_drop` = `minecraft:cobblestone` au cassage suivant | Casser 2 ; durée réelle |
| 3 | Minerai de fer, pioche en bois, puis pioche en pierre | Bois : refus `no_drop` sans entrée ; pierre : cassé, `raw_iron` appris | Casser 2 |
| 4 | Charbon (pioche), terre et herbe à main nue (`require_drop` vrai : le premier cassage, objet inconnu, est accepté et sert d'apprentissage), sable et gravier à main nue puis à la pelle | Objet appris par observation (charbon, terre, sable, gravier ou silex) ; temps distincts main nue / pelle ; avec `require_drop` ensuite accepté | Casser 2, 10 |
| 5 | Sable posé sur sable (colonne de 2), casser celui du bas | `broken` motif `refilled` (le sable du dessus tombe), bloc recassable ; noter si la lecture de preuve arrive pendant la chute (`target_changed`, case inscrite vide à tort) | Casser 8 ; `settle` |
| 6 | Feuilles à main nue (`require_drop` vrai) | Premier cassage accepté (objet inconnu) ; « rien » appris dès une observation nette ; cassage suivant accepté quand même (`drop: none`, aucun ramassage enchaîné) ; un gain ultérieur (bâton, pousse) efface « rien » | Casser 10 |
| 7 | Hache en bois presque usée (durabilité 1, préparée par commande) sur une bûche | `tool_broken: true`, `held_after: empty`, temps appris pour la hache | Casser 9 |
| 8 | `execute` direct (hors mission) `break_block` bûche avec `collect` | Ramassage enchaîné lancé (`<requête>+collect`), plus de refus `mission_required` | — |
| 9 | Ramassage d’un objet roulé à un bloc (bûche cassée en hauteur) | Recherche bornée dans les colonnes voisines, gain prouvé à la fin | Ramasser (constantes) |
| 10 | Arbre de 5 à 6 bûches à 1,5 bloc du joueur ; `delegate` d’un but `harvest {at: base, block: minecraft:oak_log, shape: column}` par la manageuse MCP | `hold_item {for_block}` (hache), visées et cassages un par un, plus haute bûche close `out_of_reach` si hors portée, feuille gênante rendue `obstructed` avec le bloc, une seule lecture d’inventaire avant et une après, gain divisé appris si même clé | Récolter 1 à 5, 7 |
| 11 | Tas de 4 bûches posées côte à côte, `shape: connected`, joueur debout à côté | Ordre du plus proche au plus loin, bloc d’appui et colonne du joueur jamais visés | Récolter 6 |
| 12 | Pendant un appui long (pierre à main nue), ouvrir l’inventaire à la main | Appui relâché (lecture F3 illisible au-delà de `blind_max`), effet `uncertain` ou `not_broken`, aucun second appui | Casser 1 (menu pendant l’appui) |

Après la série : comparer les constantes à qualifier (`default_seconds`, `learned_factor`, `settle`, `reach`, `pickup_delay`, `pickup_timeout`, `BREAK_SECONDS` de la récolte) aux mesures et proposer leurs valeurs. Variantes à faire ensuite, séparément : Forge 1.20.1 (bûches et outils de mod, tags lus dans les jars), serveur (latence, `reverted`).

#### Résultats de 10.102 (2026-12-18, `main` après 9fa7efa, avec les corrections ci-dessous)

Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant la série (IDENTIQUE). Moteur appelé par `Engine.propose` dans un processus d'opérateur (étapes 1 à 7, 12), et par `mc.py json --screen` pour `collect` (2, 8, 9). Les temps mesurés comprennent la latence de détection, de 0,1 à 0,2 s environ.

| Étape | Résultat en jeu |
| --- | --- |
| 1 | `hold_item {for_block: stone}` : pioche en bois prise dans l'inventaire principal, menu ouvert, lu et refermé, en 3,3 s. Le premier `break_block` de la session était refusé `observation_stale` : la préparation à froid (suiveur, version, tags) vieillissait la lecture au-delà de 0,5 s. **Corrigé** : une seule relecture, sans entrée. |
| 2 | Pierre cassée en 1,125 s (vanilla 1,15 s). Ramassage enchaîné **`drops_missing`** : la pierre est bien ramassée en case 1, mais la lecture d'inventaire n'identifie pas la case (35 cases lues, 1 non lue), donc rien n'est appris. Écart ouvert. |
| 3 | Fer à la pioche en bois : refus `no_drop` (données du jeu), sans appui. Pioche en pierre : `holdfor`, puis cassé en 1,36 s. |
| 4 | Charbon à la pioche en bois en 2,47 s (vanilla 2,25 s). À main nue : terre 0,72 s, herbe 0,84 s, sable 0,98 s, gravier 1,12 s. Charbon à main nue : `still_there` après le budget, refus sûr. À la pelle en bois : sable 0,58 s, gravier 0,64 s, mais avec `require_drop: false`. La pelle, déplacée par `hold_item` (chemin de partage par clics), n'a pas son **dessin appris** : `held_item_unknown`. Écart ouvert. |
| 5 | Sable sur sable : le premier cassage est prouvé avec le motif `target_changed` et non `refilled`. Le sable tombé est recassé sans difficulté. |
| 6 | Feuilles à main nue, `require_drop` vrai : deux cassages acceptés (0,48 et 0,53 s). Sans ramassage, « rien » n'est pas appris. |
| 7 | Hache en bois à 1 de durabilité, sur une bûche : `tool_broken: true`, `held_after: empty`, 1,70 s (vanilla 1,5 s). Dessin de la hache appris pendant `hold_item`. |
| 8 | `execute` direct hors mission, avec `collect` : ramassage enchaîné `drops_collected`, gain `oak_log: 1` prouvé, plus de `mission_required`. |
| 9 | Bûche en hauteur : premier essai, `uncertain` : preuve finale `unreadable` (attribuée d'abord à la pluie), attente restée en mémoire, abandonnée par le joueur. **Rejouée** : par temps clair, puis deux fois sous la pluie : `confirmed` `target_changed`, ramassage enchaîné `drops_collected`, gain `oak_log: 1` à chaque fois. Sous la pluie, 96 lectures complètes de F3 sur 96 sont bonnes (bloc visé et ciel). Face au ciel, la lecture réduite du suivi ne prouve pas l'absence de bloc visé : appui poursuivi à l'aveugle jusqu'à la borne (`released: unreadable`, 25 lectures inutilisables), temps non mesuré. |
| 10 | Arbre de 6 bûches, feuilles autour, hache dans l'inventaire principal, `delegate` `harvest {shape: column}`. Avant correction : arrêts `observation_unavailable` puis `effect_unverified` sur une bûche vue face au ciel (cause ci-dessous). Après correction : `hold_item` de la hache, puis 6 bûches cassées une par une (deux preuves face au ciel), et un seul ramassage : gain `oak_log: 6`, 36 cases lues avant et après, aucune non lue, en 40,8 s. La feuille du sommet est close `outside_area` (rayon de cassage de la session). Zone de la session élevée à y = -50 (copie locale de la configuration) : avec la zone d'origine, la 5e bûche est close `outside_area`, comme attendu. Non joué : feuille gênante devant une bûche, bûche hors de portée. |
| 11 | Tas de 4 bûches reliées (`shape: connected`), dont une à côté du joueur. Premier essai : 2 cassées sur 4, de la plus proche à la plus lointaine ; une bûche close `obstructed` par une autre bûche du tas, qui n'était jamais découverte. **Corrigé** (`HarvestPlan.defer`, `seen_empty`) puis rejoué : 4 sur 4, la bûche masquée après celle qui la cachait, 4 appuis au journal, gain `oak_log: 4`, en 62,4 s (21 sondes). 12 cases vides closes `seen_empty` (regard traversant), le sol sous les bûches refusé `block_mismatch` avant tout appui, la colonne du joueur close `unsafe_overhead` sans visée. Arbre en colonne rejoué ensuite sans régression (6 bûches ; gain 5, une bûche tombée de haut ayant roulé hors de la colonne ramassée). |
| 12 | Ramassage de toutes les colonnes de chute (`bab8367`), rangée de 5 bûches en `connected`, joueur à moins de 2 blocs. Premier passage : la première bûche ramassée pendant la série déclenche la bulle de recette, qui masque la ligne du bloc visé : visée `uncertain`, arrêt (attente abandonnée par le joueur). **Corrigé** (relecture de la cible sans entrée) puis rejoué : 5 sur 5, 5 appuis, gain prouvé `oak_log: 5` et appris (1 par bloc, `divided`), en 94,7 s ; 3 colonnes de chute visitées sans menu (indice de la barre : 2, 3, puis 5), la dernière sautée car l'indice comptait déjà une bûche par bloc. Arbre de 6 bûches sous un feuillage : 6 cassées, gain 5 (`gain_not_divisible`, rien appris) ; la sixième avait roulé à 5 blocs au sud du tronc, derrière le joueur, hors de la recherche bornée (8 colonnes voisines). |
| 12 | Inventaire ouvert à la main pendant l'appui sur la pierre : appui relâché (« ligne xyz de F3 absente »), effet `uncertain`, réconciliation `uncertain` (menu masqué), aucun second appui, aucune touche restée enfoncée. |

Autres constats :

- Le monde de qualification fait tourner le temps et la météo. Pendant la série, la nuit, la pluie et un marchand ambulant sont arrivés. La préparation remet désormais `/time set 1000` et `/weather clear`.
- Face à une herbe toute proche, la longue liste de tags F3 déborde et `target_block` devient illisible : l'observation refuse de démarrer, ce qui est sûr.
- **Cause de la preuve `unreadable` face au ciel, corrigée** : F3 écrit `Mem: %2d%%` et `Allocated: %2d%%`. Sous 10 %, deux espaces se suivent (`Mem:  6%`), et le lecteur de glyphes refusait tout texte à deux espaces consécutives. Une ligne illisible dans la colonne de droite interdit d'établir « rien n'est visé ». L'échec dépendait du ramasse-miettes de Java, d'où son intermittence ; il était aussi la cause probable du premier échec de l'étape 9 sous la pluie. Les lecteurs de F3 (`screen_f3.f3_reader`, `F3_MAX_BLANK_RUN = 2`) admettent désormais deux espaces ; trois restent refusées. En jeu : 113 lectures de `Mem:  X%` lues, bloc visé OK.
- Les messages d'erreur du protocole JSON arrivent avec des accents remplacés quand la sortie de `mc.py json` est lue en UTF-8 sous Windows. À vérifier : encodage de la sortie standard.

### 10.103 Procédure à jouer sur `main` : refaire la pose (10.100) avec le dessin des icônes

**Jouée le 2026-12-18** (résultats à la fin de la section ; rédigée le même jour par le chantier « Poser des blocs »). À jouer sur `main` après la fusion, avec l'accord du joueur : Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE attendu), échelle 4, configuration de 10.100 (`placing {blocks [minecraft:oak_log, minecraft:cobblestone], radius 6}`), fichier d'arrêt prêt. Outils d'opérateur locaux de 10.100 (ignorés par Git) : préparation de l'inventaire et essai de pose, configuration de pose de la qualification. Préparation de l'inventaire : 4 bûches de chêne en case 0, de la pierre taillée (`cobblestone`) dans l'inventaire principal (pas dans la barre), un établi posé à portée.

| Étape | Action | Ce qu'il faut mesurer ou constater |
| --- | --- | --- |
| 0 | Lecture seule en vue de jeu (`observe`), avant tout menu. | Barre : case choisie 0, quantité 4, objet **inconnu** (« dessin jamais appris » ou « aucun dessin d'objet appris » si la calibration n'a pas encore de dessin). Aucun dessin ne doit être inventé. |
| 1 | Ouvrir l'inventaire du joueur par le moteur (`hold_item {item: minecraft:oak_log}` : la barre étant inconnue, il passe par le menu), puis refermer. | Fichier de calibration : clé `drawings` apparue, une entrée par objet identifié et visible (bûche comprise) ; `drawing_collisions` vide ; aucune écriture si rien de nouveau à une seconde ouverture. Durée de l'action. |
| 2 | Lecture seule en vue de jeu. | Case 0 identifiée `minecraft:oak_log` par le **dessin** (motif « dessin exact de l'objet »), quantité 4. Recommencer après une rotation de la vue (autre fond derrière la barre : ciel, feuillage, sol) : même résultat. Noter tout pixel d'objet qui diffère (lumière, mipmap, échelle). |
| 3 | `place_block {target: case au sol libre à 2,5 blocs, item: minecraft:oak_log}` (refait l'essai 1 de 10.100). | `placed`, face `up`, bûche visible dans F3 à la cible, quantité 3 lue par le dessin + chiffres. Délai d'apparition (`settle`), nombre de lectures de preuve, orientation obtenue (constat). |
| 4 | Même pose sur une cible dont l'appui est l'**établi** (face latérale ou dessus). | Sneak (`key.sneak` du profil) maintenue pendant l'impulsion, établi **non ouvert**, `sneaked: true`, Sneak relâchée ensuite (vérifier qu'aucune touche ne reste enfoncée). Hauteur des yeux accroupi (1,27 attendu) : face prouvée ou `face_ambiguous`. |
| 5 | Plan de poses `place_blocks` de 3 bûches en ligne (sous-mission, voir [monde-poser.md](monde-poser.md)), dernière cible volontairement occupée par un bloc. | Deux poses prouvées une par une, arrêt sur la troisième (`target_occupied`, aucune entrée pour elle), compte rendu `placed` / `failed_at` / `remaining`. |
| 6 | `place_block {item: minecraft:cobblestone}` alors que la pierre n'est que dans l'inventaire principal : d'abord `hold_item {item: minecraft:cobblestone}`. | Pile ramenée dans la barre, dessin de la pierre appris au passage, pose prouvée. |
| 7 | Après la série : relire la barre avec 3 objets différents visibles. | Aucune fausse identification ; une case jamais vue dans un menu reste inconnue. |
| 8 | QP2b, appuis de forme partielle ([monde-poser.md](monde-poser.md), QP2b) : porte (basse et haute, fermée et ouverte, deux charnières), trappe (basse, haute, ouverte), portillon (dans un mur ou non), bouton (sol, mur, plafond), levier, enclume, table d'enchantement, tailleur de pierre, lit (tête et pied). Lecture seule d'abord, puis une pose accroupie par famille. | Propriétés lues dans F3 (ensemble et ordre exacts des noms, tags toujours après, couleur réelle de `true` estimée à (84, 252, 84)), en lecture complète et réduite. Côté réel de chaque boîte (centre de face visé confirmé par F3). Case posée = voisine par la face touchée (face intérieure d'une porte fermée, dessus d'une trappe basse, d'un lit, d'une table d'enchantement, face avant d'un bouton). Accroupi : rien ne s'ouvre, ne bascule ni ne s'enfonce, état de l'appui inchangé. Marge `face_margin` (0,1) contre un bouton et le dessus d'un levier, refus attendu contre la tranche d'une porte. Visée provisoire contre une trappe fermée au sol vue depuis la case voisine. Hauteur des yeux accroupi. |

À consigner pour chaque étape : `main` utilisé (commit), réponse JSON, journal du moteur (motifs), durée, état du monde (IDENTIQUE après restauration). Toute fausse identification par le dessin est un **arrêt** de la série : la signaler et ne pas continuer les poses.

#### Résultats de 10.103 (2026-12-18, `main` après 9fa7efa, avec les corrections ci-dessous)

Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant la série (IDENTIQUE), échelle 4, `placing {blocks [oak_log, cobblestone], radius 6}`, `start_anywhere`. Capacités appelées par `Engine.propose` (`internal=True` pour `hold_item` et `inspect_block`), et `place_blocks` par `mc.py json --screen` (`delegate`).

| Étape | Résultat en jeu |
| --- | --- |
| 0 | Case 0 inconnue (« aucun dessin d'objet appris »). |
| 1, 2 | `hold_item {item: oak_log}` confirmé en 1,7 s, dessin appris. Ensuite, en vue de jeu, `oak_log` est identifié par le dessin (« dessin exact »), quantité 4, sur fond de prairie, de ciel et de sol. |
| 3 | Pose prouvée en 2,4 s (dessus du sol, non accroupi) ; quantité lue 3 ensuite. |
| 4 | Contre la face sud de l'établi : `sneaked: true`, établi non ouvert, aucune touche restée enfoncée, en 5,8 s. Le dessus de l'établi à 2,5 blocs est refusé `support_obstructed` : aucun regard ne touche ce dessus à la fois debout et accroupi à cette distance. Défaut découvert ici : après `hold_item`, le premier mouvement de souris suivant la fermeture d'un écran (inventaire, chat) est perdu par le client, d'où `raw_input_not_delivered`. **Corrigé** par l'amorce de la souris (`prime_mouse`, voir plus bas). |
| 5 | `place_blocks` de 3 : deux poses prouvées, arrêt sur la troisième `target_occupied`, compte rendu `placed` / `failed_at` / `remaining`, en 9,1 s. Le refus vient après la visée (rotations émises) mais sans appui d'utilisation. |
| 6 | `hold_item {item: cobblestone}` depuis l'inventaire principal en 2,2 s : pierre en case 1, dessin appris, pose prouvée. |
| 7 | Terre et bûche de bouleau (jamais vues dans un menu) restent **inconnues** sur trois fonds ; aucune fausse identification. |
| 8 | QP2b, sous-ensemble : appui revérifié par `inspect_block`, puis pose accroupie au-dessus, avec le joueur à 0,85 bloc de l'appui. Posés : trappe basse et haute fermées, table d'enchantement, tailleur de pierre, enclume, pied de lit (de 3,9 à 6,7 s). Bouton et levier au sol : refus `support_obstructed`. Dans tous les cas, l'état de l'appui reste inchangé (`execute if block`). Depuis 1,4 bloc, la trappe basse est refusée : la visée provisoire du centre de la case passe au-dessus. Non joués : portes, portillon, boutons et leviers muraux ou au plafond, tête de lit. |

Corrections apportées pendant la série (simulation, puis vérifiées en jeu) :

- **Amorce de la souris** (`ScreenControl.prime_mouse`, actif dans `build_screen_control`). Au premier regard de la session, ou après toute lecture hors vue de jeu (`ScreenAdapter.last_menu_seq`), le moteur émet un mouvement d'un count sans preuve attendue, puis relit F3 avant le regard prouvé. Le plan vient de `screen_aim.mouse_prime`.
- **`inspect_block` inscrit dans la carte du terrain** le bloc qu'il prouve (source `probe`). La pose suivante connaît ainsi un appui de forme partielle (visée accroupie, puis provisoire).
- **Cassage** : une relecture si la préparation à froid a vieilli la lecture complète (voir 10.102, étape 1).

### 10.104 Livraison A : cadre commun des essais en jeu

**Non jouée.** Niveau de preuve actuel de tout ce qui suit : **simulation seulement** ([eau et bateaux](eau-et-bateaux.md)). Les valeurs citées sont des suppositions à remplacer, pas des mesures. Les sections vont du moins risqué au plus risqué : lecture seule, gestes du joueur, regard, maintien sur place, nage, bateau, but complet, plongée, interruptions. Une section n’est commencée que si la précédente n’a laissé aucun arrêt inexpliqué.

**Accord et cadre.** Accord du joueur avant **chaque série** d’entrées. Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification-Nature` ([monde de qualification naturel](monde-qualification.md#monde-de-qualification-naturel)), **restauré avant chaque série** (`restaurer.py --monde MinecraftIA-Qualification-Nature`, comparaison IDENTIQUE) puis après la dernière. De jour, `/time set 1000`, `/weather clear`, santé et faim pleines, F3 affiché, fichier d’arrêt surveillé, F8 à portée. Un opérateur reste au clavier : **après un arrêt d’urgence ou une perte de focus, aucune entrée ne suit, et c’est au joueur de ressortir de l’eau à la main**.

**Préparation commune.** Les sites se repèrent ou se construisent par commandes d’opérateur après chaque restauration ; les ajouter à la référence figée demande un accord distinct du joueur. Coordonnées relevées dans `captures/monde-nature/reperes.md` (ignoré par Git), jamais dans le dépôt. `config.local.json` : clé `screen`, zone de rayon 64 au plus, `start_anywhere: true`, `water: {"max_dive_seconds": 8}`.

| Site | Contenu |
| --- | --- |
| G | Berge en herbe au ras de l’eau |
| P | Berge de pierre, sable ou gravier au ras de l’eau (témoin sans longues étiquettes) |
| H | Berge un bloc plus haute que l’eau |
| M | Berge murée (deux blocs de haut) sur quelques cases, à côté d’une berge basse |
| E | Eau libre d’au moins 12 blocs de long |
| L | Eau libre de plus de 30 blocs, pour le seuil nage/bateau |
| F | Eau d’au moins 6 blocs de profondeur, à ciel ouvert |

**Demande.** Les capacités de l’eau sont internes. Chaque « demande » ci-dessous est `Engine.propose(nom, args, observation, internal=True)`, appelée par un script d’opérateur local non versionné, comme en 10.102 et 10.103, avec les capacités internes du backend et la clé `water` chargées comme le fait `mc.py`. Toute une série reste dans **un seul processus** : la carte des fluides, les berges d’entrée et le bateau de la session ne vivent qu’en mémoire. Le but `move_to` passe par `mc.py json --screen` (`delegate`). Aucune eau n’est connue avant un `scan_area {targets: [...], water: true}`.

**À consigner à chaque étape :** commit, demande, réponse complète (champs `swim` ou `boat`), motifs, durée, valeurs mesurées, état du monde après restauration. **Arrêt de la série** pour tous les essais : issue annoncée réussie alors que l’écran la contredit, `in_water` à `false` sur un joueur dans l’eau, touche restée enfoncée, perte de santé non expliquée, ou air à la moitié (10 bulles sur 20 points) sans remontée.

**Ce que ce monde ne permet pas d’essayer** (le monde n’a pas été relevé pour cette procédure) :

- serveur multijoueur (latence, autres joueurs, bateau d’un autre joueur venu seul), Forge, fluides et bateaux de mods ;
- courant : une rivière de génération naturelle est faite de sources, on n’y en attend pas (à constater). La dérive sous courant n’est mesurable que si de l’eau qui coule est construite par commandes ;
- la présence des sites M, L et F n’est pas garantie : sinon les construire par commandes, et noter qu’il s’agit d’une eau construite ;
- la portée du regard au-delà de ce que la zone de 64 blocs permet ;
- les rapides, chutes, colonnes de bulles, glace et lave (livraison B : [10.118 et suivantes](#10118-livraison-b--cadre-commun-des-essais-en-jeu)).

#### Premiers essais proposés, sans plonger

Proposition du 2026-12-24 ; **l’ordre des essais reste à décider par le joueur**. Personne n’entre dans l’eau.

| Ordre | Section | Entrées du moteur | Ne passer à la suite que si |
| --- | --- | --- | --- |
| 1 | [10.105](#10105-lecture-seule--la-ligne--targeted-fluid-), sites G et P | Aucune : le joueur vise à la main | l’eau et `minecraft:empty` sont lus |
| 2 | [10.148](#10148-lecture-seule--lignes--targeted-fluid--et--targeted-block--ensemble), site O | Aucune : le joueur vise à la main | les deux lignes sont lues ensemble |
| 3 | [10.149](#10149-eau-déduite-comparée-à-la-réalité), site O | **Regard** (`scan_area` déplace la souris) | toutes les cases déduites sont de l’eau |

Le site J de 10.148 et 10.149 contient une eau qui coule : jouer avant lui l’étape 1 de [10.132](#10132-lecture-seule--source-eau-qui-coule-renouvellement), une lecture depuis la berge. Les sites se construisent par commandes d’opérateur, dans le monde de qualification restauré. L’accord du joueur est demandé avant la série, et de nouveau avant 10.149, qui envoie des entrées.

### 10.105 Lecture seule : la ligne « Targeted Fluid »

Aucune entrée du moteur : le joueur vise à la main, le script lit (`F3Reading.target_fluid`, `target_block`).

- **Préparation :** joueur à terre aux sites G, puis P, à 1, 4, 8 et 15 blocs de l’eau visée ; échelle d’interface et résolution notées.
- **Demande :** observation seule. Viser l’eau, puis le dessus d’un bloc sec au sol, puis une case d’herbe haute, puis le ciel.
- **Attendu :** l’eau est lue avec ses coordonnées ; en visant une case sans fluide, F3 affiche `minecraft:empty` (supposé d’après le code, jamais observé) ; sur l’herbe, la liste d’étiquettes peut repousser la ligne hors de l’écran : alors rien n’est appris.
- **Mesure :** pour chaque cas, ligne lue ou non, identifiant exact, distance maximale de lecture, écart entre la case calculée et la case lue à 20 blocs.
- **Constante remplacée :** `EMPTY_FLUID`, `RAY_EDGE`, `NOT_GROUND`, `SIGHT`, `EDGE`.
- **Arrêt :** eau jamais lue depuis la berge, ou `minecraft:empty` jamais affiché. Sans lui aucune case n’est prouvée sèche, donc aucune berge n’est utilisable : corriger avant toute nage.

### 10.106 Lecture seule : F3, santé et air en surface et sous l’eau

- **Préparation :** site F. Le joueur entre dans l’eau à la main.
- **Demande :** observation continue pendant qu’il flotte, saut tenu, puis plonge et reste jusqu’à la moitié de l’air.
- **Attendu :** position, angles et ligne de fluide lisibles en surface et sous l’eau ; santé et air lus dans la bande du bas ; aucune bulle à l’air plein.
- **Mesure :** part des lectures utilisables, délai d’apparition de la première bulle après l’immersion, affichage à air 0 (ne pas provoquer la noyade : le constater seulement si le joueur l’accorde, sinon noter « non constaté »), barre d’air masquée ou non par le texte de F3, hauteur lue saut tenu (minimum, maximum) et yeux au-dessus de l’eau.
- **Constante remplacée :** `DOUBT_SECONDS`, `VITALS_BAND`, `SURFACE` (8/9), `head_margin`, `HEAD_PROOF`, `FLOAT_HEIGHT`.
- **Arrêt :** air ou santé illisibles sous F3 : la nage serait refusée ou arrêtée, aucune section suivante avant correction.

### 10.107 Gestes du joueur : vitesses, flottaison, Maj et `toggleCrouch`

Aucune entrée du moteur ; le script enregistre les positions.

- **Préparation :** sites E et F ; « S’accroupir » réglé sur « maintenir », puis sur « basculer » pour le seul contrôle final.
- **Demande :** à la main : nager en ligne droite saut tenu ; lâcher l’avance ; lâcher toutes les touches ; descendre Maj tenue ; relâcher Maj puis tenir le saut ; sortir sur P en poussant.
- **Attendu :** vitesse stable, court élan après le relâchement, coulée lente sans touche, descente puis remontée.
- **Mesure :** vitesse de nage ; dérive en eau calme sur 1 s ; vitesse de coulée ; avance restante après l’arrêt ; vitesses de descente et de remontée ; blocs perdus entre le relâchement de Maj et la remontée établie ; `toggleCrouch` présent dans `options.txt`, sa valeur dans les deux réglages.
- **Constante remplacée :** `SwimLimits.speed`, `glide_seconds`, `drift_seconds`, `drift_window`, `rise_seconds` ; `DiveLimits.sink_speed`, `rise_speed`, `turn_depth` ; nom et sens de `toggleCrouch`. Les constantes de `tests/water_sim.py` et `tests/dive_sim.py` sont à corriger d’après ces mesures.
- **Arrêt :** `toggleCrouch` non lu : ne jouer ni 10.113 (débarquement) ni 10.116 (plongée).

### 10.108 Regard seul : carte et berges

- **Préparation :** joueur immobile à terre en G, puis en P.
- **Demande :** `scan_area {targets: [cases d’eau et sol des berges, 16 au plus], water: true}`.
- **Attendu :** eau inscrite, dessus prouvé sec, berge P praticable sans doute ; berge G praticable avec la case des pieds en doute, ou inconnue.
- **Mesure :** durée d’un regard complet ; cases apprises, restées douteuses et pourquoi.
- **Constante remplacée :** `LOOK_SECONDS`, `MAX_AIMS`, `MAX_LOOKS`, `MAX_BANK_RISE` (constat).
- **Arrêt :** une case sèche inscrite comme eau, ou l’inverse.

### 10.109 Maintien à la surface et arrêt d’urgence

- **Préparation :** site E balayé (10.108) ; le joueur entre dans l’eau à la main et lâche les touches.
- **Demande :** `stay_afloat {seconds: 10}`, puis 60 ; puis une demande de 60 interrompue par F8, et une autre par une perte de focus.
- **Attendu :** `afloat`, tête hors de l’eau ; après F8 ou le focus, saut relâché aussitôt, `interrupted`, aucune autre entrée.
- **Mesure :** délai jusqu’à la tête sortie ; hauteur entre deux maintiens renouvelés ; délai de relâchement après F8.
- **Constante remplacée :** `rise_seconds`, `hold_seconds`, `afloat_seconds`, `max_age`, `blind_max`, `vitals_blind`, `head_under`, `STAY_SLICE`.
- **Arrêt :** tête sous l’eau pendant le maintien, ou touche encore tenue après F8.

### 10.110 Entrée, tronçon de nage et sortie au ras de l’eau

- **Préparation :** sites P puis G, balayés depuis la terre, puis E.
- **Demande :** `enter_water {to}`, `swim_segment {to}` à 3, 6 puis 12 blocs, `leave_water {seconds: 60}` ; au moins cinq sorties par berge.
- **Attendu :** `entered`, `arrived`, `landed` avec `in_water: false` ; herbe : berge d’entrée retenue.
- **Mesure :** durées d’entrée, de tronçon et de sortie ; écart latéral et à l’arrivée ; dérive annoncée (`drift`) ; taux de sortie par essai.
- **Constante remplacée :** `SwimLimits.max_distance`, `corridor`, `end_tolerance`, `settle`, `aim_tolerance`, `heading_tolerance`, `start_delay`, `block_window`, `block_ratio`, `min_ground_speed`, `lateral_share`, `max_legs`, `enter_seconds`, `enter_depth`, `ENTER_REACH`, `WALK_PITCH`, `exit_seconds`, `land_seconds`, `land_still`, `land_inside`, `exit_tries`, `max_banks`, `ENTRY_KEPT`, `PROOF_DRIFT`, `zone_margin`, `Pace.enter`, `leave`, `swim`, `leg`.
- **Arrêt :** `exit_failed` sur P, ou joueur resté dans l’eau sans maintien après un échec.

### 10.111 Berge un bloc plus haute et glissade le long d’une berge

- **Préparation :** sites H et M balayés ; en M, une berge basse reste reliée par l’eau vue (retour).
- **Demande :** `leave_water {seconds: 60, to: [x, z]}` vers H (dix fois) ; puis vers une case murée de M, obstacle non lu posé par commande après le balayage.
- **Attendu :** H : sortie réussie ou `exit_failed` après les essais (le nageur simulé ne s’y hisse pas) ; M : monté à côté, avance relâchée aussitôt, `landed` avec la case réelle, ou `bank_unproven`.
- **Mesure :** taux de sortie en H ; glissade le long de M ; délai entre la montée et le relâchement ; lectures avec le joueur posé sur le rebord, centre au-dessus de l’eau.
- **Constante remplacée :** `MAX_BANK_RISE` (la ramener à 0 si H échoue), `Pace.doubt`.
- **Arrêt :** avance encore tenue à terre, sauts répétés sur la terre ferme, ou `in_water: false` sans preuve.

### 10.112 Observation depuis la surface

- **Préparation :** eau L, berge de départ connue, berge d’en face non balayée.
- **Demande :** `enter_water`, puis `look_afloat {targets}` (16 cases au plus) depuis 3, 8 et 15 blocs, puis `leave_water`.
- **Attendu :** `looked`, cases lointaines apprises, aucune touche de déplacement, tête hors de l’eau.
- **Mesure :** durée d’une lecture complète en flottant (aucune garde ne joue pendant ce temps), lecture de F3 en mouvement, distance utile au ras de l’eau (7 à 8 blocs supposés).
- **Constante remplacée :** `look_tolerance`, `look_turns`, `look_settle`, `look_seconds`, `max_turns`, `max_turn`, `SURFACE_TRIES`, `SAME_PLACE`, `MAX_SURFACE_LOOKS`, `MAX_AFLOAT_CELLS`, `NEAR_EDGE`.
- **Arrêt :** la lecture complète dure assez pour que la tête passe sous l’eau.

### 10.113 Bateau : gestes du joueur, puis pose, embarquement, débarquement

- **Préparation :** site E ou L. Bateaux donnés par commande : chêne, chêne avec coffre, radeau de bambou.
- **Demande (à la main, lecture seule) :** poser, viser le bateau, monter, avancer, lâcher, tourner, descendre en regardant dans les quatre directions, contre P et contre H ; casser à la main puis avec un outil.
- **Attendu :** entité lue (`boat` ou `chest_boat` en 1.20.6) ; hauteur assise stable ; descente dans le sens du regard.
- **Mesure :** entité lue ; hauteur des pieds assis (bateau, radeau) et hauteur de flottaison ; vitesse, inertie (distance et durée après relâchement), rotation en degrés par seconde et après relâchement, bornes du regard à bord ; lieu de descente et distance au centre ; nombre de coups et portée ; délai avant que l’objet revienne ; dimensions.
- **Constante remplacée :** `seat_boat`, `seat_raft`, `float_height`, `width`, `height`, `dismount`, `push_speed`, `coast`, `turn_rate`, `hit_reach`, `max_hits`, `hit_wait`, `collect_seconds`, `reach`.
- **Demande (moteur), ensuite :** `scan_area` des neuf cases, `hold_item {item}`, `place_boat {at}`, `board_boat`, puis `sail_segment` jusqu’à la berge (10.114) et `leave_boat {seconds: 60}`. Essai témoin : `leave_boat` au large, refusé `bank_too_far` sans appui.
- **Attendu :** `placed` (entité et quantité −1), `boarded`, `landed`. Depuis C9, un bloc interactif, douteux ou non lu derrière l’eau ou la coque fait refuser la pose et l’embarquement sans appui ([10.146](#10146-essais-des-procédures-a-et-b-modifiés-par-b5-c8-et-c9)).
- **Mesure :** durées de pose et d’embarquement, délai d’apparition du bateau, taux de réussite.
- **Constante remplacée :** `reach_margin`, `settle`, `read_interval`, `place_reads`, `board_seconds`, `spacing`, `steady_height`, `steady_flat`, `board_radius`, `min_shift`, `still_error`, `seat_tolerance`, `top_tolerance`, `leave_hold`, `leave_seconds`, `blind_max`, `poll`, `search`, `aim_tolerance`, `max_turns`, `max_turn`, `BOAT_REACH`, `Pace.launch`, `board`, `unboard`.
- **Arrêt :** second bateau posé pour une seule demande, `boarded` à terre, `landed` dans l’eau, ou Maj encore tenue.

### 10.114 Navigation et reprise

- **Préparation :** eau L balayée sur tout le couloir, une berge basse à chaque bout ; aucun autre bateau près du site.
- **Demande :** `sail_segment {to: [x, z]}` à 4, 8 puis 16 blocs, avec un départ cap opposé ; contre la berge ; `leave_boat` ; `recover_boat` à terre, puis dans l’eau.
- **Attendu :** `arrived`, joueur assis, arrêt à 0,95 bloc du bord ; `recovered`, un bateau de plus dans la barre rapide.
- **Mesure :** précision d’arrêt, temps pour trouver le cap, durées d’un tronçon et d’une reprise, dérive d’un bateau quitté.
- **Constante remplacée :** `SailLimits` : `max_distance`, `half_width`, `margin`, `kept`, `min_tap`, `probe`, `pulse`, `tolerance`, `wide`, `window`, `min_move`, `settle`, `damp`, `slow`, `glide_seconds`, `arrive`, `edge`, `stall_move`, `max_stalls`, `progress_seconds`, `max_turns`, `max_strokes`, `seconds`, `blind_max`, `poll`, `aim_tolerance` ; `Pace.sail`, `sail_leg`, `recover` ; `SAIL_LEG`, `MAX_RECOVERIES`, `MAX_FOLLOW`, `RECOVER_MARGIN`.
- **Arrêt :** bateau lancé hors de l’eau vue, coup donné sans lecture du bateau visé, joueur à l’eau non signalé.

### 10.115 But `move_to` et seuil nage/bateau

- **Préparation :** eau L ; une série sans bateau, une avec un bateau dans la barre rapide ; départs à terre et dans l’eau.
- **Demande :** `delegate` `{"kind": "move_to", "at": [x, y, z], "seconds": 300}` sur des largeurs de 8, 15, 25 et 40 blocs ; un `request_cancel` au milieu de l’eau.
- **Attendu :** `succeeded` / `arrived` ; sans bateau la nage, avec bateau le bateau au-delà d’une trentaine de blocs (calcul supposé depuis C5, C6 et C9 : 27,1 s fixes puis 0,44 s par bloc, contre 15 s puis 0,78 s ; [10.146](#10146-essais-des-procédures-a-et-b-modifiés-par-b5-c8-et-c9)) ; annulation : au sec avant de rendre la main.
- **Mesure :** durée totale par largeur et par moyen, durées fixes du bateau (tenir, poser, monter, descendre, reprendre), largeur réelle à partir de laquelle le bateau gagne.
- **Constante remplacée :** toutes les durées de `Pace` (`walk` et `crouch` sont à confirmer en eau proche, `step` et `drop` sur la berge), `RETURN_MARGIN`, `SEARCH_GAIN`, `DOUBT_COST`, `Pace.unseen`, `MIN_RESCUE`, `LEAVE_SLICE`, `MAX_LEAVES`, `MAX_REFUSED`, `REST`, `MAX_REST`, `MAX_LOST`, `MAX_FAILURES`, `MAX_CROSSINGS`, `MAX_LAUNCHES`, `MAX_BOAT_FAILURES`, `MAX_PLACE_MOVES`, `MAX_MOVE_ACTIONS`, `move_run.MAX_REFUSALS`.
- **Arrêt :** but rendu avec le joueur dans l’eau sans maintien, ou demi-tour trop tardif.

### 10.116 Plongée

- **Préparation :** site F, ciel ouvert, air plein, un opérateur prêt à ressortir à la main ; « S’accroupir » sur « maintenir ».
- **Demande :** balayer la colonne ; `dive_to {to: [x, y, z]}` à 2 blocs, puis 3, 4 et 5 sous la surface ; témoin à 6 avec 8 s, refusé `dive_too_long` ; témoin avec « basculer », refusé `sneak_toggled`.
- **Attendu :** `dived`, tête ressortie avant l’échéance ; aucun appui pour un refus.
- **Mesure :** `dive_seconds`, `deepest`, marge d’air à la sortie ; temps pendant lequel Maj relâchée se lit encore tenue (`modifiers_held`) ; air lu pendant et après la descente.
- **Constante remplacée :** `max_dive_seconds` (défaut 8), `release_seconds`, `release_wait`, `turn_depth`, `center_tolerance`, `swim_tries`, `miss_margin`, `DiveLimits.start_delay`, `block_window`, `block_ratio`, `low_air` (seuil 10), `DOUBT_SECONDS`.
- **Arrêt :** `dive_overrun`, air à 10 ou moins, remontée non engagée après le relâchement : fin de la série de plongée.

### 10.117 Interruptions en action

- **Préparation :** sites et bateau des sections précédentes, une série restaurée par essai.
- **Demande :** F8, puis perte de focus, pendant `enter_water`, `swim_segment`, `leave_water`, `look_afloat`, `dive_to`, `place_boat`, `sail_segment`, `leave_boat`, `recover_boat` ; puis `reconcile`.
- **Attendu :** toutes les touches et boutons relâchés, **aucune** remontée ni autre entrée, `in_water` / `in_boat` vrais ou `null` ; la réconciliation ne fait que lire.
- **Mesure :** délai de relâchement, état rendu par rapport à l’écran.
- **Constante remplacée :** aucune.
- **Arrêt :** toute entrée émise après l’arrêt.

Après la procédure : reporter les valeurs mesurées dans le code (tâche distincte, avec ses tests) et dans le [tableau des constantes](eau-et-bateaux.md#constantes-à-qualifier). Une étape non jouée reste « simulation seulement ».

### 10.118 Livraison B : cadre commun des essais en jeu

**Non jouée.** Niveau de preuve actuel de tout ce qui suit : **simulation seulement** ([eau et bateaux](eau-et-bateaux.md), sections B1 à B3). Les valeurs citées sont des suppositions à remplacer, pas des mesures. Les sections vont du moins risqué au plus risqué : lecture seule, glace à pied, courant, bulles, chute, sous la glace, marge de lave et détour, passage de blocs, feu puis eau, bateau et feu, interruptions. Une section n’est commencée que si la précédente n’a laissé aucun arrêt inexpliqué. Les sections de la nage de la [procédure A](#10104-livraison-a--cadre-commun-des-essais-en-jeu) (10.105 à 10.110) sont jouées d’abord : sans elles, aucune section dans l’eau.

**Accord et cadre.** Ceux de 10.104 : accord du joueur avant **chaque série** d’entrées, monde `MinecraftIA-Qualification-Nature` ([monde de qualification naturel](monde-qualification.md#monde-de-qualification-naturel)) **restauré avant chaque série** (comparaison IDENTIQUE) puis après la dernière, opérateur au clavier, fichier d’arrêt surveillé, F8 à portée, F3 affiché. **Après un arrêt d’urgence ou une perte de focus, aucune entrée ne suit : c’est au joueur de sortir de l’eau, de la lave ou du feu à la main.**

**Préparation commune.** Les sites se construisent par commandes d’opérateur après chaque restauration ; les ajouter à la référence figée demande un accord distinct du joueur. Coordonnées dans `captures/monde-nature/reperes.md`, jamais dans le dépôt. `config.local.json` : clé `screen`, zone de rayon 64 au plus, `start_anywhere: true`, `water: {"max_dive_seconds": 8}` ; `breaking` (`{"blocks": ["minecraft:ice"], "radius": 16, "require_drop": false}`) seulement pour 10.124 ; `placing` (`blocks` : le bloc plein du passage, `radius`) seulement pour 10.126.

| Site | Contenu |
| --- | --- |
| K | Bandes de glace, de glace compactée et de glace bleue d’au moins 16 blocs, avec un témoin en pierre ; puis un bord devant de l’eau, devant un vide d’un bloc et devant un trou de lave |
| C | Canal d’eau qui coule, à fond plein, entre deux berges basses |
| N | Deux bassins faits de sources, d’au moins 4 blocs de profondeur, l’un sur un bloc de magma, l’autre sur du sable des âmes, avec de l’eau calme à côté |
| Q | Chute d’eau de 2, puis 4 blocs, ouverte à l’air sur un côté, avec bassin et berge en bas et en haut |
| I | Bassin couvert de glace : deux trous distants de 3 blocs, puis un seul trou |
| V | Sol de pierre plat avec une lave de source dans une fosse, au niveau du sol, sans rien d’inflammable à 8 blocs, et une eau peu profonde à côté |

**Protection.** Lave et feu : la première série d’une section se joue avec un joueur protégé (survie avec `/effect give @s minecraft:fire_resistance 600 0 true`, santé et faim pleines) ou en créatif. En créatif, les barres de santé et d’air ne sont pas affichées (supposé, à constater) : les capacités qui les exigent devraient alors refuser. Une série sans protection ne se joue qu’après une série protégée sans écart ; accord donné par le joueur le 2026-12-24, pour les mondes de qualification seulement. N’utiliser `water_breathing` pour aucune mesure : un air qui reste plein après 2 s d’immersion est jugé inconnu et arrête la demande.

**Demande.** Comme en 10.104 : chaque capacité interne est demandée par `Engine.propose(nom, args, observation, internal=True)` depuis un script d’opérateur local non versionné, toute la série dans **un seul processus** (cartes, contact retenu et bateau de la session ne vivent qu’en mémoire). Les cases sont d’abord visées par `scan_area {targets: [...], water: true}`, eau, lave, glace, fonds et air compris. Les buts `move_to` passent par `mc.py json --screen` (`delegate`).

**À consigner à chaque étape :** commit, demande, réponse complète (champs `swim`, `fire` ou `boat`, `lava_passages`), motifs, durée, valeurs mesurées, protection active, état du monde après restauration. **Arrêt strict de la série**, pour toutes les sections : issue annoncée réussie que l’écran contredit ; `in_water` à `false` sur un joueur dans l’eau, ou `extinguished` sur un joueur en feu ; touche restée enfoncée ; entrée après un arrêt d’urgence ; contact imprévu avec la lave ou le feu ; perte de santé non expliquée ; air à la moitié sans remontée. Après un arrêt strict dans une section de lave ou de feu, aucune autre section de lave avant correction.

**Ce que ce monde ne permet pas d’essayer** (le monde n’a pas été relevé pour cette procédure) :

- aucune présence de glace, de colonne de bulles, de chute, de courant ou de lave utilisable n’est garantie : tous les sites sont construits par commandes, à noter comme tels. Rien n’est conclu pour les rapides, les chutes ou les lacs de lave naturels ;
- le Nether (lave sans eau : `no_known_water`), les colonnes de bulles d’un océan profond ;
- serveur (latence, autres joueurs), Forge, blocs et fluides de mods ;
- un joueur en feu **sans contact lu** (flèche, éclair) : la réaction ne le reconnaît pas ;
- la mort, la noyade et le pire cas sans protection : ils ne sont pas provoqués.

### 10.119 Lecture seule : lave, glace et bulles vues par F3

Aucune entrée du moteur : le joueur vise à la main, depuis un sol sûr à 4 blocs au moins de la lave.

- **Préparation :** sites V, K, N, Q, C.
- **Demande :** observation seule. Viser la lave (source puis qui coule), un bloc de feu, chaque glace, le fond des bassins à travers l’eau, l’eau qui tombe et l’eau qui coule.
- **Attendu :** identifiants lus (`minecraft:lava`, glaces, `magma_block`, `soul_sand`, `fire`) ; les bulles elles-mêmes ne sont pas lues par F3.
- **Mesure :** pour chaque cas, ligne lue ou non, identifiant exact, distance maximale ; identifiant d’une lave et d’une eau qui coulent ; hauteur des fluides.
- **Constante remplacée :** `SOURCE_HEIGHT`, `FLOWING_HEIGHT`, `FIRE_BLOCKS`, `MAX_DEPTH`.
- **Arrêt :** lave lue comme autre chose, ou case de lave prouvée sèche. Aucune section de lave avant correction.

### 10.120 Glace à pied

- **Préparation :** site K, bandes balayées ; les bords sans lave d’abord, joueur protégé pour le bord devant la lave.
- **Demande :** à la main d’abord : marcher et courir accroupi puis lâcher sur chaque glace ; puis `walk_segment {to: [x, z]}` de 4, 8 puis 12 blocs, et vers le bord de l’eau, du vide, puis de la lave ; une marche d’un bloc qui arrive sur la glace.
- **Attendu :** marche accroupie, avance relâchée avant l’arrivée, arrêt à la tolérance ; retenu au bord du vide et de l’eau ; devant la lave, tronçon raccourci ou refusé `ice_slide_hazard` ; `ice_landing` sans place libre.
- **Mesure :** vitesse accroupie et debout sur chaque glace, **distance d’arrêt** après le relâchement, délai jusqu’à l’arrêt constaté, écart entre la distance calculée et la distance lue.
- **Constante remplacée :** `SLIPPERINESS`, `NORMAL_SLIP`, `AIR_DRAG`, `TICK`, `REACTION`, `STOP_MARGIN`, `SPEED_WINDOW`, `ICE_STOP_SECONDS`.
- **Arrêt :** distance d’arrêt réelle plus longue que la distance calculée, ou joueur qui quitte le bord.

### 10.121 Courant

- **Préparation :** site C, berges balayées, eau du canal et ceinture de 3 cases vues.
- **Demande :** nage à la main pour mesurer la dérive ; puis `cross_current {to: [x, z]}` sur un courant faible, puis plus fort ; témoin avec une case non balayée, refusé `belt_unknown` sans entrée.
- **Attendu :** `crossed`, à la case demandée ou en biais sur la même rive ; courant trop fort : `current_too_strong`, retour vers une berge connue.
- **Mesure :** dérive (blocs/s) selon le courant, vitesse de nage contre et avec, écart d’arrivée.
- **Constante remplacée :** `belt`, `shift`, `exit_path`, `tries`.
- **Arrêt :** joueur porté hors des cases vues, ou laissé dans l’eau sans maintien.

### 10.122 Bulles

- **Préparation :** site N balayé, fonds compris ; air plein ; « S’accroupir » sur « maintenir ».
- **Demande :** à la main : entrer dans chaque colonne, touches relâchées, puis saut tenu ; puis `leave_pull` sur le magma et `ride_bubbles` sur le sable des âmes, en faible profondeur d’abord.
- **Attendu :** `clear` hors de la colonne qui aspire ; `lifted` seulement avec une poussée mesurée, sinon remontée ordinaire ; `pulled_down` sur une aspiration non annoncée.
- **Mesure :** **vitesses verticales** sans touche, saut tenu et Maj tenue, en eau calme puis dans chaque colonne ; durée de la sortie d’une colonne.
- **Constante remplacée :** `SETTLE`, `WINDOW`, `EXPECTED`, `ESCAPE_SECONDS`, `LIFT_PROOF`, `TURN_TOLERANCE`, `TURN_SECONDS`.
- **Arrêt :** joueur plaqué au fond, ou aucune remontée avant la moitié de l’air.

### 10.123 Chute

- **Préparation :** site Q balayé, côté ouvert compris.
- **Demande :** à la main : monter saut tenu, descendre Maj tenue, sortir par le côté ; puis `follow_fall {to: [x, y, z]}` à 2 blocs en descente, en montée, puis à 4 ; témoins : 5 blocs (`fall_too_high`), côté fermé (`no_side_exit`).
- **Attendu :** `climbed` ou `descended`, tête sortie ; tout arrêt sort par le côté ouvert.
- **Mesure :** **vitesse de montée et poussée de la chute**, vitesse de descente, durée de la sortie et de la retombée.
- **Constante remplacée :** `max_fall`, `climb_speed`, `sink_speed`, `out_seconds`, `splash`, `enter_seconds`, `block_window`, `block_ratio`.
- **Arrêt :** joueur resté dans la colonne, ou sortie par le côté manquée.

### 10.124 Sous la glace

- **Préparation :** site I balayé, air plein, opérateur prêt à casser la glace à la main. La durée de cassage est d’abord apprise à terre, sur un bloc de glace isolé, avec l’objet qui sera tenu (`break_block`).
- **Demande :** à la main d’abord : passer d’un trou à l’autre ; casser la glace au-dessus de la tête dans l’eau, à la pioche puis à main nue, en faible profondeur. Puis `swim_under_ice {to: [x, z]}` à 3 blocs ; `leave_ice` avec un trou connu ; `leave_ice` sans trou, à la pioche. Témoins : sans permission (`breaking_not_permitted` ou refus de sortie), durée non apprise (`break_time_unknown`).
- **Attendu :** `emerged` ; `broken` rempli seulement si la case est relue occupée par le joueur.
- **Mesure :** vitesse sous la glace ; **durée de cassage à terre et sous l’eau**, leur rapport (supposé 25) ; durée totale du passage ; marge d’air à la sortie.
- **Constante remplacée :** `UNDERWATER_SLOWDOWN`, `IceLimits` (`speed`, `reserve`, `entry`, `clearance`, `under_edge`, `aim_seconds`, `break_seconds`, `reach`), `UNDER_DRIFT`, `LOOK_UP`.
- **Arrêt :** `dive_overrun`, air à la moitié sous la glace, ou appui sur un autre bloc que la glace attendue. Ne pas essayer `leave_ice` à main nue avant que la durée mesurée tienne dans l’air disponible.

### 10.125 Marge de lave et détour

Joueur protégé.

- **Préparation :** site V, lave balayée avec ses voisines ; un détour sûr plus long que la ligne droite.
- **Demande :** `move_to` de part et d’autre de la fosse ; témoin avec une voisine de la lave jamais vue ; `walk_segment` vers une case de la marge (refusé avant toute touche) ; le joueur placé à la main dans la marge, puis `move_to` qui en sort.
- **Attendu :** détour hors de la marge, jamais de pas qui y entre ; `no_route` si rien de sûr n’est connu.
- **Mesure :** distance minimale réelle à la lave pendant la marche ; **portée utile de la marge** : distance où un joueur, sa glissade ou une lave qui coule peuvent encore se toucher ; cases refusées pour doute, lectures manquantes.
- **Constante remplacée :** `LAVA_MARGIN`, `DOUBT_MARGIN`.
- **Arrêt :** pied ou corps à moins d’une case de la lave sur un trajet ordinaire.

### 10.126 Passage de blocs

Joueur protégé, survie : en créatif la quantité ne baisse pas.

- **Préparation :** site V : lave d’un bloc, puis de 3, puis de 6, au niveau sous les pieds, sans détour ; blocs pleins non inflammables en barre rapide ; « S’accroupir » sur « maintenir ». Le corps, la tête et les côtés du passage sont balayés.
- **Demande :** à la main : s’accroupir au bord et poser devant soi, pour mesurer le débord. Puis `move_to` au travers. Témoins : permission `placing` absente, pile trop petite, « basculer » (`sneak_toggled`).
- **Attendu :** `lava_passages` avec `crossed`, chaque bloc posé et prouvé avant d’y marcher ; refus avant le premier pas pour les témoins ; pose incertaine : le but s’arrête, joueur immobile.
- **Mesure :** **pose accroupie au bord** (débord maximal retenu, face visible, F3 à l’œil debout et abaissé), écart à l’axe, durée par colonne et par pose, fréquence de `no_proven_passage`.
- **Constante remplacée :** `OVERHANG`, `ROW_TOLERANCE`, `MAX_GAPS`, `MAX_COLUMNS`, `WALK_SECONDS`, `PLACE_SECONDS`, `HOLD_SECONDS`, `FLAMMABLE`, `MAX_PASSAGES`, `PASSAGE_MARGIN`.
- **Arrêt :** joueur qui quitte le bord, Maj relâchée pendant une pose, ou pas sur un bloc non prouvé.

### 10.127 Feu puis eau

Joueur protégé d’abord ; sans protection ensuite (accord du 2026-12-24, monde de qualification seulement), pour un seul bloc de feu au bord de l’eau, jamais dans la lave.

- **Préparation :** site V : un bloc de feu sur pierre, une lave peu profonde d’un bloc avec un sol sûr à côté, eau connue à quelques blocs, tout balayé.
- **Demande :** à la main, protégé : toucher le feu puis la lave et observer l’effet. Puis, le joueur placé dans le feu ou la lave à la main, `escape_fire {}` ; témoins sans eau (`no_known_water`), sans contact (`not_burning`).
- **Attendu :** `extinguished`, joueur relu dans l’eau, tête sortie ; aucune autre action admise tant que le contact est retenu (`fire_first`), sauf après une issue sans solution comme `no_known_water`. Depuis B5, un nouveau contact rend alors la priorité à la réaction, trois fois au plus ([10.143](#10143-nouveaux-contacts-avec-la-lave-fire_renewals)).
- **Mesure :** **durées de brûlure** après le dernier contact (supposées 8 s pour le feu, 15 s pour la lave) ; **vitesse dans la lave**, au sol et glissades ; durée totale, tronçons ; lisibilité de F3, santé et air avec les flammes à l’écran.
- **Constante remplacée :** `BURN_SECONDS`, `FireLimits` (toutes : `reach`, `max_legs`, `lava_speed`, `ground_speed`, `glide`, `lava_glide`, `lava_window`, `lava_move`, `corridor`, `near`, `aim_tolerance`, `heading_tolerance`, `steer_until`, `max_turns`, `start_delay`, `block_window`, `block_ratio`, `fall`, `max_age`, `blind_max`, `pause`, `still`, `rest_max`, `wet_seconds`, `full_air`), `FIRE_SPAN`, `PROOF_DRIFT`, `MAX_ESCAPES`.
- **Arrêt :** joueur resté dans la lave sans avancer, entrée dans la lave depuis un sol sûr, lecture illisible à cause des flammes.

### 10.128 Bateau et feu

Joueur protégé.

- **Préparation :** eau connue, bateau de la session, berge près du site V, sans lave au contact de l’eau (elle la changerait).
- **Demande :** joueur assis sans feu : `escape_fire` (refusé `aboard`, sans entrée). Puis, contact provoqué à terre juste avant d’embarquer ou par l’opérateur à bord, `sail_segment`, `leave_boat`, `recover_boat`, et un `move_to` en cours.
- **Attendu :** naviguer et descendre restent permis à bord ; `recover_boat` attend la réaction ; le but rejoint la berge la plus proche d’abord.
- **Mesure :** possibilité réelle de brûler assis, effet de l’eau sous la coque, nombre de pas interrompus.
- **Constante remplacée :** `MAX_SEAT_BURNS`.
- **Arrêt :** `escape_fire` qui envoie une touche à bord. Si aucun contact ne peut être provoqué à bord sans risque, noter « non constaté ».

### 10.129 Interruptions en action

- **Préparation :** sites des sections précédentes, une série restaurée par essai, joueur protégé pour la lave et le feu.
- **Demande :** F8, puis perte de focus, pendant `walk_segment` sur la glace, `cross_current`, `leave_pull`, `ride_bubbles`, `follow_fall`, `swim_under_ice`, `leave_ice` (pendant l’appui), le passage de blocs (marche et pose) et `escape_fire` (lave, trajet, eau) ; puis `reconcile`.
- **Attendu :** toutes les touches et boutons relâchés, **aucune** remontée ni autre entrée, état incertain ou inconnu ; la réconciliation ne fait que lire.
- **Mesure :** délai de relâchement, état rendu par rapport à l’écran.
- **Constante remplacée :** aucune.
- **Arrêt :** toute entrée émise après l’arrêt.

Après la procédure : reporter les valeurs mesurées dans le code (tâche distincte, avec ses tests) et dans le [tableau des constantes](eau-et-bateaux.md#constantes-à-qualifier). Une section ou une mesure non jouée reste « simulation seulement ».

### 10.130 Livraison C : cadre commun des essais en jeu

**Non jouée. Partiel : simulation seulement** ([eau et bateaux](eau-et-bateaux.md), sections C1 à C6, C8, C9 et B5). Les valeurs citées sont des suppositions à remplacer, pas des mesures. Les sections vont du moins risqué au plus risqué : durées et lectures (10.131 à 10.133), pêche, seau d’eau, trajets en bateau, coffre, passagers, fabrication, interruptions, puis feu et lave en dernier (10.142 à 10.145). Une section n’est commencée que si la précédente n’a laissé aucun arrêt inexpliqué.

**À jouer d’abord.** Procédure A : 10.105 à 10.110 avant toute section où le joueur peut tomber à l’eau, 10.113 et 10.114 avant 10.137 à 10.140. Procédure B : 10.119, 10.125 et 10.127 avant 10.142 à 10.145. Les essais de A et B que B5, C8 et C9 modifient sont en [10.146](#10146-essais-des-procédures-a-et-b-modifiés-par-b5-c8-et-c9).

**Accord et cadre.** Ceux de [10.104](#10104-livraison-a--cadre-commun-des-essais-en-jeu) et de [10.118](#10118-livraison-b--cadre-commun-des-essais-en-jeu) : accord du joueur avant **chaque série** d’entrées, Minecraft Java 1.20.6 vanilla en solo, monde `MinecraftIA-Qualification-Nature` **restauré avant chaque série** (comparaison IDENTIQUE) puis après la dernière, de jour, opérateur au clavier, F3 affiché, fichier d’arrêt surveillé, F8 à portée. **Après un arrêt d’urgence ou une perte de focus, aucune entrée ne suit : c’est au joueur de sortir de l’eau, du feu ou de la lave, et de reprendre l’eau versée, à la main.**

**Préparation commune.** Sites construits par commandes d’opérateur après chaque restauration, coordonnées dans `captures/monde-nature/reperes.md` (ignoré par Git). `config.local.json` : clé `screen`, zone de rayon 64 au plus, `start_anywhere: true`. `crafting_tables` seulement en 10.140 ; `placing` absente, sauf mention.

| Site | Contenu |
| --- | --- |
| S | Trois bassins de pierre d’un bloc de profondeur : une source seule ; deux sources côte à côte ; un carré de 2 × 2 sources |
| R | Une source sur un sol de pierre plat, qui s’écoule librement sur 7 cases, avec une chute d’un bloc au bout |
| D | Sol de pierre plat d’au moins 17 × 17 cases, sans eau, trou, lave ni plante |
| B | Quai de pierre au ras d’une eau d’au moins 3 blocs de fond plein, avec des variantes derrière le bateau : pierre, tonneau, coffre, porte, dalle, clôture, varech, herbe marine |
| L | Eau libre de 20, 30, 34, 45 puis 60 cases de large entre deux berges basses (site L de 10.104, élargi) |
| T | Trait de lave de source dans le sol de D : 1, puis 3, puis 5 cases de long sur toute la largeur, sans détour, 8 cases de sol connu devant |
| Z | Fosse fermée de pierre, d’une case sur un bloc de profondeur, à 3 cases du joueur, sans rien d’inflammable à 8 blocs |

**Demande.** Comme en 10.104 : une capacité interne est demandée par `Engine.propose(nom, args, observation, internal=True)` depuis un script d’opérateur local non versionné, toute la série dans **un seul processus**. Les buts `bucket`, `fish` et `move_to` passent par `mc.py json --screen` (`delegate`). Les cases sont d’abord visées par `scan_area {targets: [...], water: true}`.

**À consigner à chaque étape :** commit, demande, réponse complète (champs `bucket`, `fish`, `boat`, `fire`, `bucket_uses`, `water_left`, `boat_built`, `boat_chest`, `rider`), motifs, durée, valeurs mesurées, protection active, état du monde après restauration.

**Arrêt strict de la série**, pour toutes les sections : issue annoncée réussie que l’écran contredit ; second clic pour une seule demande ; objet perdu ou répandu ; touche restée enfoncée ; entrée après un arrêt d’urgence ; joueur dans l’eau avec `in_water` à `false` ; perte de santé non expliquée ; contact imprévu avec la lave ou le feu. Après un arrêt strict dans une section de feu ou de lave, aucune autre section de feu ou de lave avant correction.

**Ce que ce monde ne permet pas d’essayer** (il n’a pas été relevé pour cette procédure) :

- le Nether : refus `evaporates`, lave qui s’étale de 8 cases (`NETHER_SPREAD`), feu sans aucune eau ;
- une dimension de mod où l’eau s’évapore, les fluides, blocs, bateaux et poissons de mods, Forge ;
- un serveur : latence, autre joueur qui remplit le coffre, casse le bateau ou monte dedans ;
- la laisse d’un bateau (BAT-10) : la 1.20.6 est avant `LEASH_VERSION` ; le geste n’est pas écrit ;
- les entités propres à chaque bateau, qui n’existent qu’après la 1.21.1 ;
- la lave qui coule sur une longue pente naturelle : seule une coulée construite par commandes est possible ;
- la mort, la noyade et le pire cas sans protection : ils ne sont pas provoqués.

Ni rivière, ni animal, ni banc de poissons n’est garanti près d’un site : les animaux sont appelés par commande, à noter. Les prises de pêche sont aléatoires et dépendent du biome : leur nature ne prouve rien.

### 10.131 Durées d’un regard sur le bateau et d’un bloc nommé

**À mesurer en premier de la livraison C** : ces deux durées fixent le seuil entre nage et bateau, et l’utilité de la fabrication. Regard et lecture seulement, aucun clic.

- **Prérequis :** joueur immobile à terre au site B, bateau de chêne posé à la main à deux blocs, aucun menu.
- **Geste :** 1. Le script tourne le regard (`ScreenControl.look_by`) vers les neuf points du dessus de la coque (`boat_rider.GRID`), avec une lecture complète après chacun, dix fois. 2. Il appelle `aimed_block`, puis fait une lecture complète, vingt fois, regard fixe. 3. Plus tard, en 10.137, relever la durée réelle de `place_boat`, `board_boat` et `recover_boat`.
- **À lire :** durée de chaque regard, lecture comprise ; durée d’`aimed_block`, étalonnage compris ; part des lectures où l’entité `boat` est lue.
- **Réussite :** neuf points lus « bateau » à chaque examen ; médiane et pire cas notés. Conséquence, **calculée** avec les autres durées supposées de `Pace` :

| `SURVEY_LOOK_SECONDS` | Coût fixe du bateau | Seuil nage ou bateau | Fabrication |
| --- | --- | --- | --- |
| 0,25 s (supposé) | 27,1 s | une trentaine de cases | utile à partir d’une cinquantaine |
| 0,4 s | 29,8 s | une quarantaine | utile à partir d’une soixantaine |
| 0,5 s et plus | 31,6 s et plus | au moins 45 | presque jamais utile : un trajet se cherche à 64 colonnes au plus |
| 0,8 s | 37 s | une soixantaine | sans utilité |

  Un regard compte dix-huit fois par trajet, `NAMED_BLOCK_SECONDS` trois fois. Chaque seconde fixe de plus éloigne le seuil d’environ trois cases.
- **Constantes mesurées :** `SURVEY_LOOK_SECONDS`, `NAMED_BLOCK_SECONDS`, `SURVEY_TOLERANCE`, `STEP` de `boat_rider.py`.
- **Arrêt :** bateau lu à côté de sa place, ou entité non lue sur plus d’un point sur neuf : ni 10.137 à 10.140 avant correction.

### 10.132 Lecture seule : source, eau qui coule, renouvellement

- **Prérequis :** sites S et R, joueur à terre ; un seau vide pour l’étape 2.
- **Geste :** 1. À la main, viser la source de R, puis chaque case d’eau qui coule jusqu’à la chute ; idem en S. Le script ne fait que lire. 2. À la main, prendre une source dans chacun des trois bassins de S, regard gardé sur la case.
- **À lire :** `F3Reading.target_fluid` (case et identifiant) à chaque visée ; images entre le clic et le retour de la source.
- **Réussite :** `minecraft:water` pour une source, `minecraft:flowing_water` pour une eau qui coule, sans exception ; bassin seul et bassin de deux sources vidés de la source prise ; carré de 2 × 2 renouvelé.
- **Constantes mesurées :** `SOURCES`, `SOURCE_HEIGHT`, `FLOWING_HEIGHT`, `AIM_HEIGHT`, `MIN_CHORD` ; délai de renouvellement (0,25 s supposé, écrit dans la documentation seulement) ; règle « deux sources voisines » de `bucket.renewal`.
- **Arrêt :** une eau qui coule nommée comme une source, ou l’inverse. Aucune section de seau avant correction : la preuve de C1 en dépend.

### 10.133 Lecture seule : blocs désignés derrière un bateau à quai

- **Prérequis :** site B, un bateau posé à la main devant chaque variante ; puis une eau de plus de 20 blocs de fond si elle existe, sinon noter « non constaté ».
- **Geste :** le joueur vise la coque depuis le quai, à 1, 2 et 3 blocs, puis l’eau de la case de pose sans bateau. Le script lit `aimed_block`, une lecture complète, puis `boat_sight`. Ensuite, à la main, main vide puis bateau tenu : un clic « utiliser » sur le varech et sur l’herbe marine.
- **À lire :** bloc visé, son identifiant, et le motif que donnerait la garde (`BoatSight.aim`).
- **Réussite :** aucun motif pour la pierre, le varech, l’herbe marine et rien ; `interactive_target` pour tonneau, coffre et porte ; `target_doubtful` pour dalle et clôture. Le clic sur les deux plantes n’a aucun effet propre.
- **Constantes mesurées :** `WATER_PLANTS` ; distance maximale du bloc désigné (20 blocs) ; fréquence de `target_doubtful` sur des berges **ordinaires**, herbe comprise.
- **Arrêt :** un tonneau, un coffre ou une porte lus comme permis. Si une berge ordinaire refuse souvent, le noter : un trajet abandonne le bateau après deux refus au plus (10.137).

### 10.134 Pêche

- **Prérequis :** quai au ras d’une eau d’au moins 8 blocs, 2 blocs de fond, de jour, sans pluie ni décor rouge ; canne neuve, puis canne presque usée ; inventaire avec au moins deux cases vides.
- **Geste :** 1. Lecture seule, canne lancée à la main : le script lit la bande du bouchon et la santé. 2. `fish_once {"seconds": 45}`, eau visée. 3. `delegate` `{"kind": "fish", "quantity": 1}`, regard d’abord ailleurs, puis `quantity` 3. 4. Témoins : loin de l’eau, inventaire plein, canne presque usée, `seconds` 60 sans touche.
- **À lire :** champ `fish` (`outcome`, `reason`, `samples`, `max_gap`, `line_in_water`), compte rendu du but (`casts`, produits, `other`).
- **Réussite :** `struck` seulement sur une vraie touche ; `quantity_reached` avec une prise relue en inventaire ; témoins : `no_water_in_range` ou `water_not_targeted`, `inventory_full`, `rod_worn`, et `no_bite` ou `budget_exhausted`, sans lancer superflu.
- **Constantes mesurées :** d’abord la cadence de la bande (`SAMPLE_SECONDS`, `MAX_GAP`) et la durée des relectures (`CHECK_SECONDS`). Puis `CAST_MIN`, `CAST_MAX`, `CAST_IDEAL`, `CAST_DEPTH`, `LOOK_UP_DEGREES` ; `RED_MIN`, `RED_OTHER_RATIO`, `DARK_LEVEL`, `CELL`, `MIN_PIXELS`, `MIN_HEIGHT`, `MAX_PIXELS`, `MAX_HEIGHT_RATIO`, `CROSSHAIR_RADIUS`, `REGION` ; `SETTLE_SECONDS`, `ARM_SECONDS`, `BASELINE_FRAMES`, `STEADY_PX`, `STEADY_RATIO`, `DIP_MIN_PX`, `DIP_RATIO`, `MAX_DIP_RATIO`, `SIDE_RATIO`, `BITE_FRAMES`, `BAD_FRAMES`, `LOST_FRAMES`, `DEFAULT_WAIT`, `AIM_DEGREES`, `AIM_BLOCKS`, `REEL_SETTLE`, `BAR_WIDTH`, `MIN_ROD_FILL` ; `PICKUP_SECONDS`, `MAX_EMPTY_CASTS`, `MAX_NO_GAIN`, `MAX_AIMS` et `MAX_FISH_ACTIONS` de `fish_run.py`.
- **Arrêt :** `frames_too_sparse` à chaque lancer (cadence insuffisante : la suite n’apprend rien), prise annoncée sans objet en inventaire, ou ligne restée à l’eau non signalée.

### 10.135 But `bucket` avec de l’eau

- **Prérequis :** sites S et D, survie (en créatif l’objet tenu ne change pas), un seau vide, puis une pile de trois ; une case libre dans la barre rapide, puis aucune.
- **Geste :** `delegate` `{"kind": "bucket", "action": "fill", "fluid": "water", "at": [...]}` sur chaque bassin de S, depuis 2 puis 10 blocs ; `action: "empty"` sur D contre un bloc de pierre. Témoins : une case d’eau qui coule, une case d’eau devant un tonneau, un appui en feuilles, une pile sans case libre.
- **À lire :** champ `bucket` : `status`, `reason`, `proof`, `fluid_present`, `held`, `seen` ; durée entre la dernière lecture et le clic.
- **Réussite :** `filled` ou `emptied` en un seul clic ; `proof` vaut `held_and_fluid` dans les bassins sans renouvellement, `held_renewing` dans le carré de 2 × 2 ; devant de la pierre, jamais `target_unread` (C8). Témoins : `not_a_source`, `interactive_target`, `no_stand` ou `support_refused`, `no_free_slot`, sans clic.
- **Constantes mesurées :** `BucketLimits` (`reach`, `reach_margin`, `edge`, `settle`, `read_interval`, `reads`), `GRAZE`, `WATERLOGGED` ; bornes de `bucket_run.py` : `MAX_BUCKET_ACTIONS`, `EXPECTED_ACTIONS`, `MAX_MOVES`, `MAX_LOOKS`, `LOOK_TRIES`, `MAX_STANDS` ; durée ajoutée par `aimed_block`.
- **Arrêt :** un second clic, un seau annoncé plein et resté vide, ou un bloc ouvert par le clic.

### 10.136 Seau en trajet : dérive due au courant, sans lave

**À mesurer avant tout usage du seau près d’une lave.** D’après les durées supposées par le code, l’eau versée à trois cases (`STAND`) atteint le joueur au bout de 1,25 s, alors que la reprise n’est demandée qu’après 0,75 s à 2 s d’attente, plus le regard et ses lectures. Le joueur sera donc sans doute poussé avant ou pendant la reprise.

- **Prérequis :** site D balayé, seau d’eau en main, joueur immobile, quatre cases libres derrière lui.
- **Geste :** 1. À la main : verser à trois cases et ne plus bouger, debout puis accroupi. 2. Par le script : `empty_bucket {"at": [...], "fluid": "water"}` à trois cases, attente de `flow_seconds(n)` pour n de 1 à 6, puis `fill_bucket` au même endroit ; cinq essais par durée. 3. De même dans la case des pieds, avec `"underfoot": true`.
- **À lire :** position toutes les 0,1 s du clic à la reprise ; heure d’arrivée du courant ; distance à la source au moment de la reprise ; `status` et `reason` de la reprise ; cases encore mouillées après `DRAIN_SECONDS`.
- **Réussite :** eau **reprise** (`filled`, source disparue) à chaque essai, joueur encore à portée (4,25 blocs) et poussé à l’opposé de l’eau ; aux pieds, dérive nulle ou presque. Une eau **laissée** est un échec de l’essai, même si elle est bien signalée.
- **Constantes mesurées :** `STAND`, `PUSH_ROOM`, `SLOPE`, `CALM`, `FLOW_REACH`, `WASH_REACH`, `FLOW_START`, `FLOW_STEP`, `DRAIN_SECONDS`, `POUR_SECONDS`, `TAKE_SECONDS`, `TAKE_TRIES`, `TAKE_PAUSE` ; `FRAGILE` avec une torche posée à 7 cases.
- **Arrêt :** joueur poussé hors de la bande prévue, ou eau laissée plus d’une fois sur cinq à une même durée. **Alors ni 10.142 ni 10.144.**

### 10.137 Trajet en bateau : seuil réel et embarquement refusé

- **Prérequis :** site L entièrement balayé, un bateau de chêne dans la barre rapide, aucun établi déclaré. Pour le témoin, l’opérateur pose un tonneau derrière la coque **après** l’issue `placed`.
- **Geste :** `delegate` `{"kind": "move_to", "at": [...], "seconds": 400}` sur 20, 30, 34, 45 puis 60 cases, avec puis sans bateau. Témoin sur 45 cases, avec le tonneau.
- **À lire :** `modes`, durée totale, durée de chaque pas, `boat_left` ; pour le témoin, la suite des pas et leurs motifs.
- **Réussite :** `arrived` ; le moyen choisi est aussi le plus rapide mesuré. Témoin : `board_boat` refusé `interactive_target` sans appui, puis un second essai **d’une autre colonne** ou aucun, jamais un troisième ; s’il échoue aussi, `recover_boat`, puis la nage ([eau et bateaux](eau-et-bateaux.md#embarquement-refusé-pendant-un-trajet)). Noter si l’autre colonne a suffi.
- **Constantes mesurées :** `Pace.launch`, `board`, `survey`, `recover`, `sail`, `sail_leg`, `unboard`, `swim`, `leg`, `enter`, `leave` ; `MAX_BOAT_FAILURES` ; `CLEAR_SECONDS`, `CLEAR_PLACE`, `MAX_CENTERS` pendant la reprise.
- **Arrêt :** tonneau ouvert, plus de deux embarquements refusés, ou but fini avec le bateau perdu et `boat_left` vide.

### 10.138 Coffre d’un bateau

- **Prérequis :** site B, bateau de chêne à coffre posé par la session (`hold_item`, `place_boat`) ; de jour, mains vides ; « S’accroupir » sur « maintenir ».
- **Geste :** 1. À la main : clic debout, puis accroupi, sur la coque ; ouvrir, ranger un objet, le reprendre. 2. `open_boat_chest`, `close`, `recover_boat`, coffre vide. 3. Coffre rempli à la main : `open_boat_chest`, `close`, `recover_boat`. 4. `transfer_boat_chest {"direction", "item", "quantity"}` d’une pile entière, dans les deux sens. 5. Coffre lu vide, attendre plus de 20 s, `recover_boat`. 6. `move_to` à travers L avec ce seul bateau.
- **À lire :** `boat.chest` (`state`, `used`), `boat.reason`, `left`, `boat.leash` ; pour le trajet, `boat_chest`, `boat_left`, `menu_left_open`.
- **Réussite :** debout, le joueur monte ; accroupi, menu de 27 cases, `opened`, joueur à terre. Coffre vide : `recovered`. Coffre rempli : `chest_not_empty`, **aucun coup**. Après 20 s : `chest_stale`. Trajet : coffre ouvert, refermé, bateau repris. `leash.offered` faux, motif `version_without_boat_leash`.
- **Constantes mesurées :** `CHEST_SLOTS`, `PROOF_SECONDS`, `PROOF_PLACE`, `CONTAINER_WORDS` ; `Pace.chest`, `MAX_OPENINGS`, `CHEST_SECONDS`, `MAX_CLOSES` ; place où le joueur est assis dans un bateau à coffre.
- **Arrêt :** un coup sur un bateau dont le coffre n’est pas vide, contenu répandu, ou menu resté ouvert sans `menu_left_open`.

### 10.139 Passagers

- **Prérequis :** site B, bateau de chêne posé par la session contre la berge ; un cochon et une poule appelés par commande, puis un loup ; une laisse. **Aucun but ne transporte d’animal** : capacités internes seulement.
- **Geste :** 1. À la main, lecture seule : pousser l’animal contre le bateau ; viser l’animal assis, la coque devant lui, puis viser depuis le bateau ; attacher la laisse. 2. `load_rider {"entity": "minecraft:pig", "seconds": 60}`, l’opérateur amenant l’animal. 3. `check_rider`, `recover_boat` (doit refuser). 4. `board_boat`, `sail_segment`, `leave_boat`, `check_rider`. 5. Laisse tenue : `unload_rider`, puis `recover_boat`. 6. Témoins : bateau occupé par le loup ; animal retiré par commande pendant la navigation.
- **À lire :** `boat.rider`, `boat.lost`, `boat.reason`, `hits`, quantité de laisses.
- **Réussite :** `loaded`, `rider_aboard`, puis `unloaded` avec une laisse de moins et la place libre. Bateau occupé : `rider_aboard`, `rider_unverified` ou `boat_occupied`, **aucun coup**. Animal retiré : `rider_lost` avec sa dernière place connue.
- **Constantes mesurées :** montée sans joueur à bord et ses conditions ; `RIDERS`, `LOAD_SECONDS`, `RIMS`, `GRID`, `SEAT_SHIFT`, `DOCK_CLOSER`, `PROOF_ROUNDS` ; désignation par F3 d’un animal du même bateau ; délai avant qu’un animal descendu remonte (3 s de mémoire).
- **Arrêt :** un animal frappé, un clic qui l’atteint à l’embarquement, ou `rider_aboard` sur un bateau vide.

### 10.140 Bateau fabriqué pendant un trajet

**Seulement si 10.131 laisse une utilité à la fabrication.** Sinon noter « non jouée, sans utilité au seuil mesuré ».

- **Prérequis :** site L de 60 cases balayé, établi déclaré dans `crafting_tables` à quelques pas du départ et à 64 colonnes au plus de l’arrivée ; mains vides, cinq planches de chêne dans une case de la barre rapide lue, aucun bateau.
- **Geste :** `delegate` `move_to` vers l’autre rive. Témoins : planches insuffisantes ; objet en main ; annulation (`request_cancel`) pendant que l’établi est ouvert.
- **À lire :** `boat_built`, pas de la fabrication, durée de chaque étape, `menu_left_open`.
- **Réussite :** `boat_built.status` à `built`, établi refermé, bateau posé, traversée, bateau repris. Témoins : aucune fabrication, nage ; annulation : établi refermé avant de rendre la main.
- **Constantes mesurées :** `Pace.bench`, `Pace.craft`, `CRAFT_MARGIN`, `CRAFT_ACTIONS`, `CLOSE_RESERVE`.
- **Arrêt :** matériaux consommés sans bateau, seconde fabrication, ou établi resté ouvert.

### 10.141 Interruptions en action, sans feu ni lave

- **Prérequis :** sites des sections précédentes, une série restaurée par essai.
- **Geste :** F8, puis perte de focus, pendant : l’attente d’une touche et juste avant le ferrage ; le regard puis la preuve de `fill_bucket` et `empty_bucket` ; l’attente de l’écoulement en 10.136 ; `open_boat_chest` ; `load_rider` et `unload_rider` ; la fabrication, établi ouvert. Ensuite `reconcile`.
- **À lire :** délai de relâchement, dernière entrée, `line_in_water`, `water_left` (si l’essai passe par un trajet), `menu_left_open`, état rendu face à l’écran.
- **Réussite :** toutes les touches relâchées, **aucune** entrée ensuite, ni retrait de la ligne, ni reprise de l’eau, ni fermeture de menu ; ce qui reste en place est signalé ou inconnu, jamais dit absent.
- **Constantes mesurées :** aucune.
- **Arrêt :** toute entrée émise après l’arrêt.

### 10.142 Joueur éteint avec un seau d’eau

Joueur protégé (`fire_resistance`, règles de protection de 10.118). Interdite si 10.136 n’a pas réussi.

- **Prérequis :** site D, sans aucune eau connue de la session ; un feu durable d’une case (netherrack) et son entourage balayés ; un seau d’eau en barre rapide. Témoin : une eau vue, accessible, à quelques cases.
- **Geste :** le joueur est placé dans le feu à la main, puis `delegate` `move_to` vers une case à 10 blocs. Témoins : sans seau ; avec l’eau connue.
- **À lire :** suite des pas (`escape_fire`, `hold_item`, `empty_bucket`, `fill_bucket`), `bucket_uses`, `water_left`, `fire_escapes`, position pendant le versement.
- **Réussite :** `escape_fire` finit `no_known_water` sur un sol sûr ; `bucket_uses` porte `use: "fire"`, `status: "extinguished"` ; eau reprise ; le but continue. Sans seau : `no_water_bucket`, le but continue. Eau connue : la réaction y mène, rien n’est versé.
- **Constantes mesurées :** `MAX_DOUSE_MOVES`, `DOUSE_SECONDS`, `DOUSE_RADIUS`, `CALM` ; durée entre le contact et l’extinction, à comparer à `BURN_SECONDS`.
- **Arrêt :** eau versée alors que le joueur touche encore le feu, `extinguished` sur un joueur qui brûle à l’écran, ou eau laissée sans `water_left`.

### 10.143 Nouveaux contacts avec la lave (`FIRE_RENEWALS`)

Joueur **protégé**, sans exception : l’essai exige plusieurs contacts avec la lave.

- **Prérequis :** site D : une lave d’une case, au niveau du sol, balayée avec son entourage, **aucune eau connue** ni seau d’eau. Puis une coulée de lave construite, avec un sol sûr de chaque côté.
- **Geste :** le joueur est placé à la main dans la lave ; `escape_fire {}` ; demande témoin sans danger (`hold_item`) ; retour à la main dans la même colonne en moins de 15 s ; de nouveau demande témoin, `escape_fire`. Recommencer cinq fois. Puis le joueur se laisse pousser par la coulée, touches relâchées, lecture seule.
- **À lire :** à chaque tour, demande témoin admise ou refusée `fire_first` ; issue d’`escape_fire` ; taille des cartes du terrain et des fluides (une case apprise rend aussi la priorité et fausse le compte) ; dans la coulée, nombre de colonnes `(x, z)` traversées et durée.
- **Réussite :** après `no_known_water`, la demande témoin est admise ; après chaque retour, elle est refusée, trois fois au plus tant que les cartes ne changent pas ; ensuite elle reste admise. Un maintien de plus de 15 s hors de la lave efface le compte.
- **Constantes mesurées :** `FIRE_RENEWALS` : nombre réel de colonnes qu’une coulée fait traverser avant la sortie. S’il dépasse trois, la borne est trop basse. `BURN_SECONDS` par la même occasion.
- **Arrêt :** protection expirée ou proche de l’être ; `escape_fire` qui mène vers la lave ; demande témoin refusée sans fin.

### 10.144 Lave neutralisée au seau

Joueur protégé. Interdite si 10.136 n’a pas réussi.

- **Prérequis :** site T, lave, sol, côtés et cases du corps balayés ; un seau d’eau en barre rapide, clé `placing` **absente** pour imposer le seau. Puis avec `placing` et des blocs, pour constater le choix.
- **Geste :** `delegate` `move_to` de l’autre côté, sur 1, 3 puis 5 cases de lave. Témoins : une torche à 5 cases de l’eau versée ; une lave qui coule ; un détour connu.
- **À lire :** `lava_passages`, `bucket_uses`, `water_left`, bloc qui remplace chaque lave, position du joueur pendant l’écoulement, durée totale.
- **Réussite :** chaque lave relue comme un bloc avant tout pas, eau reprise, traversée accroupie, `crossed`. Avec des blocs : les blocs pour une ou deux cases, le seau à partir de trois (durées supposées). Témoins : refus dans `detail`, sans versement ; détour emprunté.
- **Constantes mesurées :** celles de 10.136 près d’une vraie lave, `MAX_CHECKS`, `WALK_SECONDS`, `HOLD_SECONDS`, `PASSAGE_MARGIN` ; bloc obtenu et délai de transformation.
- **Arrêt :** joueur poussé **vers** la lave, pas sur une case non relue, eau laissée, ou retour impossible.

### 10.145 Lave puisée, puis versée

**Dernière section.** Joueur protégé, accord distinct du joueur pour verser de la lave.

- **Prérequis :** site V de 10.118 pour puiser ; site Z balayé en entier, fosse et bords ; chemin de retrait connu de cinq cases. Un seau vide.
- **Geste :** 1. `delegate` `{"kind": "bucket", "action": "fill", "fluid": "lava", "at": [...]}`. 2. `{"kind": "bucket", "action": "empty", "fluid": "lava", "at": [...], "pour_lava": true}` dans la fosse Z. 3. Témoins de versement : sans `pour_lava` ; sur sol plat ; bloc de planches à 3 cases ; bord non balayé. 4. À la main, protégé : verser sur le sol plat de D et mesurer l’étalement.
- **À lire :** champ `bucket`, motif des témoins, distance du joueur à la lave, étalement et durée à la main.
- **Réussite :** `filled` puis `emptied` avec `held_and_fluid` ; lave restée dans la fosse. Témoins refusés **sans clic** : `lava_not_requested` (but refusé d’emblée), `player_too_close` ou `no_stand`, `flammable_near`, `surroundings_unknown`.
- **Constantes mesurées :** `LAVA_SPREAD`, `POUR_MARGIN`, `RETREAT_CLEAR`, `RETREAT_SEARCH`, `FIRE_REACH`, `MAX_FALL`, listes `FLAMMABLE_TOKENS`, `FLAMMABLE_EXACT` et `NOT_FLAMMABLE`. `NETHER_SPREAD` : non mesurable ici.
- **Arrêt :** lave hors de la fosse, feu déclaré, ou lave versée sans `pour_lava`.

### 10.146 Essais des procédures A et B modifiés par B5, C8 et C9

À jouer avec leur section d’origine, dont le reste ne change pas.

| Essai | Ce qui change | À constater en plus |
| --- | --- | --- |
| 10.113, pose et embarquement | C9 : le bloc derrière l’eau ou la coque est nommé avant le clic | Fond ou berge de pierre : `placed`, `boarded`. Tonneau, coffre ou porte : `interactive_target` ; dalle ou clôture : `target_doubtful` ; **aucun appui**. Durées plus longues de `NAMED_BLOCK_SECONDS` (pose) et de deux fois cette durée (embarquement) |
| 10.114, reprise | C5, C6 : neuf regards avant le premier coup ; coffre lu d’abord. C9 ne change rien : la touche est `key.attack` | Aucun refus dû au bloc visé ; durée des neuf regards |
| 10.115, seuil | C5, C6, C9 : coût fixe supposé de 27,1 s au lieu de 22 s, seuil d’une trentaine de cases au lieu d’une vingtaine. Un établi déclaré et des planches lues font fabriquer un bateau | Largeurs de 10.137. Sans établi déclaré, pour ne mesurer que la nage et le bateau porté |
| 10.117, interruptions | C9 : une lecture de plus précède `place_boat` et `board_boat` | F8 et perte de focus **pendant** cette lecture : aucune entrée |
| 10.126, passage de blocs | C2 : le seau d’eau est une autre issue, et le motif de refus porte les deux (`… ; seau : …`) | Jouer **sans** seau d’eau ; le détail finit alors par `no_water_bucket` |
| 10.127, feu puis eau | B5 : après `no_known_water`, un contact relu ailleurs, ou après une lecture sans contact, rend la priorité à `escape_fire`. C2 : dans un but, un seau d’eau porté sert | Après la réaction, une autre demande est admise ; après un nouveau contact, elle est refusée `fire_first`. Comptage complet en 10.143 |
| 10.128, bateau et feu | B5 : à bord, un nouveau contact ne rend rien, la réaction y étant impossible | `sail_segment` et `leave_boat` toujours admis, `escape_fire` refusé `aboard` |
| 10.129, interruptions | B5 : la réaction peut être menée une seconde fois | F8 et perte de focus pendant cette seconde réaction : rien ne suit |

**C8 ne modifie aucun essai de A ni de B** : il ne touche que le seau, que ces deux procédures n’emploient pas. Il se constate en 10.135.

Après la procédure : reporter les valeurs mesurées dans le code (tâche distincte, avec ses tests) et dans le [tableau des constantes](eau-et-bateaux.md#constantes-à-qualifier). Une section ou une mesure non jouée de la procédure C reste « partiel : simulation seulement ».

### 10.147 Livraison D : cadre commun des essais en jeu

**Non jouée. Partiel : simulation seulement** ([eau et bateaux](eau-et-bateaux.md), sections D1 à D5 et D7 à D10). Les valeurs citées sont des suppositions à remplacer, pas des mesures. Les sections vont du moins risqué au plus risqué : ce qui se lit sans plonger (10.148 à 10.150), potion à terre (10.151), gestes du joueur (10.152), trajet court sous potion (10.153, 10.154), poche d’air (10.155), combat immergé et fatigue (10.156), combat en surface (10.157), épave (10.158), monument (10.159), interruptions (10.160). Une section n’est commencée que si la précédente n’a laissé aucun arrêt inexpliqué.

**Risques, à lire avant de donner l’accord.**

- **Noyade si l’effet s’arrête d’un coup.** Sous potion, la distance n’est bornée que par la durée de l’effet moins 10 s (D9). Loin de la surface, l’air du joueur ne suffit pas au retour. L’opérateur a accepté ce risque ; `airless_over_ordinary` à `true` le signale, rien ne le refuse.
- **Poche d’air ou lave cachée derrière l’eau.** L’eau profonde est déduite (D10), pas vue. F3 ne montre ni l’une ni l’autre : la poche se découvre en y tombant, la lave au contact, par la santé qui baisse.
- **Coffre ouvert sous l’eau : 22 s sans relire l’effet, l’air ni la santé** (D4). Un effet perdu ou un coup reçu n’est vu qu’après la fermeture.
- **Santé non lue pendant un appui de cassage** (D5) : 8 s au plus, 11,5 s avec ses preuves. Un gardien tire de plus loin que ce que F3 montre.
- **Après F8 ou une perte de focus, aucune entrée ne suit**, même sous un plafond : c’est au joueur de fermer le menu et de ressortir à la main.

**À jouer d’abord.** Procédure A : 10.105 à 10.110, puis 10.116, avant toute section où le joueur entre dans l’eau (10.152 et suivantes). Procédure B : 10.122 si une colonne de bulles est proche d’un site. Procédure C : étape 1 de 10.132, avant le site J seulement, car D10 ne déduit rien d’une eau qui coule. 10.105 suffit pour jouer 10.148 et 10.149 au site O. Hors de l’eau : [10.98](#1098-bûche-ramassée-pendant-lappui--effet-jugé-incertain) et 10.102 pour le cassage, avant 10.159 ; la [procédure de survie](monde-survie.md#procédure-dessai-en-jeu-à-jouer-sur-main) pour `fight_entity` à terre, avant 10.156, 10.157 et 10.159.

**Accord et cadre.** Ceux de [10.104](#10104-livraison-a--cadre-commun-des-essais-en-jeu) et de [10.130](#10130-livraison-c--cadre-commun-des-essais-en-jeu) : accord du joueur avant **chaque série** d’entrées, Minecraft Java 1.20.6 vanilla en solo, monde `MinecraftIA-Qualification-Nature` **restauré avant chaque série** (comparaison IDENTIQUE) puis après la dernière, de jour, F3 affiché, fichier d’arrêt surveillé, F8 à portée. L’opérateur reste au clavier et connaît la sortie de chaque site.

**Préparation commune.** Sites construits par commandes d’opérateur après chaque restauration, sources d’eau seulement, coordonnées dans `captures/monde-nature/reperes.md` (ignoré par Git). `config.local.json` : clé `screen`, zone de rayon 64 au plus, `start_anywhere: true`, `water: {"max_dive_seconds": 8}` ; `chests` seulement en 10.158, `fighting` en 10.156, 10.157 et 10.159, `breaking` en 10.156 et 10.159.

| Site | Contenu |
| --- | --- |
| O | Bassin de pierre à ciel ouvert, au moins 9 × 5 cases et 5 de fond, berge de pierre au ras de l’eau |
| J | Le même, avec un surplomb qui cache une poche d’air, une plante d’eau au fond et une eau qui coule dans un coin |
| W | Deux surfaces séparées par un mur : galerie pleine d’eau de 2 blocs de haut et 3 de long, puis poche d’air fermée avec une berge. Témoin : la même poche, noyée |
| U | Bassin de 4 blocs de fond, berge basse d’un côté, enclos pour une créature appelée par commande |
| X | Fausse épave dans un bassin de 4 blocs de fond : au moins 6 blocs lisibles du bord, planches et escaliers, 3 au moins sous l’eau, un coffre visible du bord sur un fond plein |
| Y | Faux monument dans un bassin de 4 blocs de fond : au moins 6 blocs de prismarine et de briques de prismarine, place de travail sur un fond plein |

**Demande.** Comme en 10.104 : `Engine.propose(nom, args, observation, internal=True)` depuis un script d’opérateur local non versionné, toute la série dans **un seul processus**. Les buts d’épave et de monument sont **refusés par `delegate`** : le script appelle `goals.run_goal(env, {"kind": "loot_wreck", ...})` et `monument_run.run_monument_goal(env, {"kind": "monument", ...})`, `env` étant un `ScreenGoalEnv`. Un effet se donne par `/effect give @s minecraft:water_breathing 180`, **sans** l’argument qui masque les particules : de mémoire, il masque aussi l’icône.

**À consigner à chaque étape :** commit, demande, réponse complète (champs `potion`, `swim` avec `turned_back`, `airless_max`, `airless_over_ordinary`, `airless_seconds`, `stays`, `chest`, `work` ; `fight`, `break`), motifs, durée, valeurs mesurées, effets actifs, état du monde après restauration.

**Arrêt strict de la série**, pour toutes les sections : issue annoncée réussie que l’écran contredit ; `in_water` à `false` ou `head_out` à `true` sur un joueur sous l’eau ; touche restée enfoncée ; entrée après un arrêt d’urgence ; second appui ou second clic pour une seule demande ; perte de santé non expliquée ; air à la moitié sans retour engagé ; menu resté ouvert sous l’eau. Après un arrêt strict sous l’eau, aucune autre section sous l’eau avant correction.

**Ce que ce monde ne permet pas d’essayer** (il n’a pas été relevé pour cette procédure) :

- **une vraie épave, une vraie ruine, un vrai monument** : les structures y sont désactivées. X et Y éprouvent les gestes, pas la reconnaissance d’une structure générée, ni un chemin dans ses salles ;
- un océan profond, un fond à plus de 20 blocs, une grotte noyée naturelle ; aucun n’est garanti dans la zone ;
- les gardiens d’un monument entier et le grand gardien dans sa salle : seules des créatures appelées par commande sont possibles, en Facile. Le monde plat est en Paisible : rien d’hostile n’y reste ;
- la perte d’effet **loin** de la surface, la noyade, une lave réellement cachée : risques décrits, **jamais provoqués** ;
- un serveur (latence, autre joueur au coffre ou au combat), Forge, effets, blocs et créatures de mods ;
- les durées d’un effet infini, les noms de potion d’une autre langue que celle du client.

### 10.148 Lecture seule : lignes « Targeted Fluid » et « Targeted Block » ensemble

**À jouer en premier de la livraison D** : sans ces deux lignes à la fois, aucune eau profonde n’est déduite, et D3, D7, D4 et D5 refusent faute de chemin connu.

- **Prérequis :** 10.105 réussie ; site O, joueur immobile à terre, aucun menu. Pour l’eau qui coule du site J, étape 1 de 10.132.
- **Geste :** à la main, viser le fond à travers l’eau, à 1, 3 et 5 blocs de la berge, puis une paroi, puis la plante d’eau et l’eau qui coule de J. Le script ne fait que lire.
- **À lire :** `F3Reading.target_fluid` et `target_block` d’une **même** lecture complète : case, identifiant ; part des lectures où les deux sont lues ; position et angles.
- **Réussite :** `minecraft:water` à la surface **et** le bloc du fond, ensemble ; la plante est un bloc visé ; l’eau qui coule porte un autre identifiant.
- **Constantes mesurées :** distance maximale du bloc visé à travers l’eau (20 blocs supposés), `RAY_EDGE`.
- **Arrêt :** les deux lignes ne s’affichent pas ensemble, ou l’une sort de l’écran sur un fond ordinaire. **Alors D10 est infirmée** : ni 10.153, ni 10.154, ni 10.158, ni 10.159, sauf sur des cases toutes vues. 10.150, 10.151 et 10.157 restent possibles.

### 10.149 Eau déduite comparée à la réalité

Regard et commandes seulement : personne ne plonge. **Ce n’est pas une lecture seule** : `scan_area` déplace la souris, donc accord du joueur, F8 à portée.

- **Prérequis :** 10.148 réussie ; sites O puis J, contenu connu case par case.
- **Geste :** 1. `scan_area {"targets": [...], "water": true}` vers le fond de O, depuis deux places. 2. Le script note `control.fluids.deduced`. 3. L’opérateur vérifie chaque case par `/execute if block x y z minecraft:water[level=0]`. 4. De même en J, au-dessus du surplomb, de la plante et de l’eau qui coule. 5. Une lave posée à 2 cases d’une case déduite, dans une fosse à part, puis visée.
- **À lire :** cases déduites, réponse du jeu pour chacune ; `fluids.state` des mêmes cases, qui doit rester inconnu.
- **Réussite :** en O, **toutes** les cases déduites sont de l’eau. En J : la poche d’air peut être déduite à tort (erreur connue, à compter) ; rien n’est déduit derrière l’eau qui coule, ni dans la case de la plante. Près de la lave : cases effacées.
- **Constantes mesurées :** la règle de D10 elle-même, `SOURCE_TOP`, `RAY_EDGE`, `MAX_SIGHTS`, `MAX_WATER_LOOKS` (balayages nécessaires pour un chemin entier).
- **Arrêt :** une seule case déduite qui n’est pas de l’eau, hors de la poche d’air de J : règle infirmée, mêmes conséquences qu’en 10.148.

Plus tard, en 10.152, constater ce que nomme la ligne de fluide **quand l’œil est dans l’eau** : la règle suppose que c’est la case de l’œil.

### 10.150 Effets, icônes et équipement

`read_effects` ouvre et referme l’inventaire : ce n’est plus une lecture pure, mais rien ne change dans le monde.

- **Prérequis :** joueur à terre ; fenêtre large d’au moins 420 fois l’échelle d’interface (place du grand panneau, d’après le code) ; casque et bottes enchantés donnés par commande.
- **Geste :** 1. Donner tour à tour respiration aquatique, vision nocturne, grâce du dauphin, force de conduit et résistance au feu, puis les cinq ensemble. À chaque fois : lecture des icônes en vue de jeu (`look_icons`), puis `read_effects {}`. 2. Donner `minecraft:mining_fatigue` et lire `look_fatigue`, seule, puis avec les autres effets. 3. Laisser finir un effet de 30 s en lisant sans arrêt. 4. Retirer l’effet par `/effect clear`. 5. Témoins : fenêtre trop étroite, bulle de succès affichée, effet à durée infinie.
- **À lire :** icônes reconnues, `potion.effects` face à la durée écrite à l’écran, `potion.gear`, `look_fatigue` (`True`, `False` ou `None`) ; durée d’une bande d’icônes ; instant où l’icône clignotante n’est plus reconnue.
- **Réussite :** chaque effet et sa durée exacte ; fatigue `True` sur la seconde rangée ; effet retiré : absent dès la lecture suivante. Fenêtre étroite : `effects_unread`. Bulle : fatigue `None`, jamais `False`.
- **Constantes mesurées :** `HUD_PITCH`, `HUD_ROW`, `HUD_INSET`, `HUD_SLOTS`, `HUD_ROWS`, `HUD_BAND`, `HARMFUL_BAND`, `PANEL_GAP`, `PANEL_WIDTH`, `PANEL_ICON`, `PANEL_TEXT`, `PANEL_SPAN`, `DURATION_STYLE`, `VEIL_COLOR`, `VEIL_ALPHA`, `TOLERANCE`, `MIN_OPAQUE`, `MIN_VISIBLE`, `FIT_TEXELS`, `FIT_CONTRAST`, `FIT_ALPHA`, `FIT_ROWS`, `ICON_MAX_AGE`, `DURATION_MAX_AGE`, `FRAME_WAIT`.
- **Arrêt :** un effet lu alors qu’il est absent, une durée fausse, ou une fatigue dite absente alors qu’elle est affichée. Aucune section sous l’eau avant correction.

### 10.151 Potion bue à terre

- **Prérequis :** 10.150 réussie ; survie, au sec, loin de tout bloc interactif ; potions données par commande : respiration aquatique de 3 min et de 8 min, vision nocturne, une à lancer, une fiole d’eau. **Une seule sorte portée à la fois**, ici comme en 10.158 et 10.159 : `hold_item` ne distingue pas les potions entre elles.
- **Geste :** 1. `hold_item {"item": "minecraft:potion"}`, puis `drink_potion {"effect": "water_breathing", "seconds": 60}`. 2. La même demande aussitôt après. 3. `seconds` à 300 alors que l’effet de 3 min court. 4. Témoins : autre potion, potion à lancer, fiole d’eau, tonneau visé, mouton visé. 5. F8, puis perte de focus, pendant le maintien.
- **À lire :** `potion.status`, `reason`, `pressed`, `duration`, `effects` avant et après, objet tenu.
- **Réussite :** `drunk`, fiole vide en main, une seule potion bue. Deuxième demande : `potion_not_needed`, sans appui. Témoins refusés sans appui : `potion_mismatch`, `not_a_potion`, `target_interactive`. Interruption : touche relâchée, aucune entrée ensuite.
- **Constantes mesurées :** `DRINK_SECONDS`, `DRINK_SETTLE`, `ICON_AFTER`, `WATCH_STEP`, `MIN_GAIN` ; durée totale de la demande, à comparer à `ENTER_SECONDS` de `monument.py`.
- **Arrêt :** deux potions bues, une potion lancée, `drunk` sans effet, ou bloc ouvert par l’appui.

### 10.152 Gestes du joueur sous l’eau, sous effet

Aucune entrée du moteur ; le script enregistre. Ces mesures fixent la durée de tout retour : **aucun trajet du moteur sans elles.**

- **Prérequis :** 10.106, 10.107 et 10.116 ; 10.150 ; site O, respiration aquatique de 8 min. Pour les bulles de la poche, site W, **sans** effet.
- **Geste :** à la main : 1. nager à l’horizontale entre deux eaux, monter, descendre, tourner, s’arrêter ; 2. tenir sa hauteur par brefs appuis de saut ; 3. se poser au fond, toutes touches relâchées, 10 s ; 4. rester 30 s sous l’eau sous effet ; 5. sans effet, passer dans la poche de W, y respirer, revenir ; 6. viser un coffre, un bloc et une créature tête sous l’eau.
- **À lire :** vitesses, élan, position du joueur posé, air affiché, ligne de fluide avec l’œil dans l’eau, `target_entity` et sa distance, durée d’une lecture réduite et d’une lecture complète.
- **Réussite :** vitesses au moins égales à celles supposées (1,5 bloc/s à plat, 2 à la verticale) ; air resté à 20 sous effet ; joueur posé lu immobile ; dans la poche, l’air baisse puis remonte peu à peu ; sous l’eau, il ne remonte jamais.
- **Constantes mesurées :** `CaveLimits` : `speed`, `climb`, `turn_seconds`, `corner_seconds`, `dip`, `rise`, `reverse_seconds`, `release_seconds`, `glide_seconds`, `speed_window`, `check_seconds`, `fill_seconds` ; `AirProof` : `STEP`, `LAG`, `FLOOR`, `STEADY`, `AGREE` ; `WreckLimits.rest` ; portée de « Targeted Entity » dans l’eau.
- **Arrêt :** une vitesse réelle plus lente que la supposée, ou un air qui baisse sous effet : corriger les bornes avant 10.153.

### 10.153 Trajet immergé court sous potion

- **Prérequis :** 10.148, 10.149, 10.151 et 10.152 réussies ; site O balayé du bord ; effet d’au moins 3 min. Place visée à 3 blocs de fond et 3 blocs au plus de l’entrée : même sans effet, l’air ordinaire suffit au retour.
- **Geste :** 1. Témoin sans effet : `swim_breathing {"to": [...]}`. 2. `read_effects {}`, `enter_water`, `swim_breathing {"to": [...]}`, `leave_water`. 3. Avec `"seconds": 5`, puis 30. 4. Un obstacle posé sur le chemin après le balayage. 5. F8, puis perte de focus, en route. 6. Témoin : durée lue depuis plus de 120 s. 7. Seulement si tout a réussi, et avec un nouvel accord : 6 puis 9 blocs, à ciel ouvert.
- **À lire :** `swim.status`, `stays`, `turned_back`, `airless_max`, `airless_over_ordinary`, `dive_seconds` réel face à la durée prévue ; durée de la recherche du chemin ; cases écartées (`fluids.rejected`).
- **Réussite :** sans effet, `effect_absent` sans entrée ; `visited`, tête ressortie au départ, séjour tenu ; obstacle : `path_blocked`, retour, et la case n’est plus reprise ; durée ancienne : `duration_too_old`. Après F8 : tout relâché, rien ne suit, `in_water` à `true`.
- **Constantes mesurées :** `TripLimits` : `margin_seconds`, `ready_seconds`, `gap`, `drift`, `slice_seconds`, `max_nodes` ; `CaveLimits` : `margin_seconds`, `arrive`, `arrive_speed`, `corridor`, `aim_tolerance`, `push_tolerance`, `block_window`, `block_min`, `max_nodes` ; `UNDER_DRIFT`.
- **Arrêt :** retour plus long que `airless_max` moins le séjour, `effect_overrun`, `stale` répété (lectures trop lentes), ou joueur hors de son chemin sans demi-tour.

### 10.154 Effet retiré en route, tout près de la surface

Le demi-tour est la seule réponse à une perte d’effet. Il s’éprouve **à 3 blocs de la surface au plus**, jamais plus loin.

- **Prérequis :** 10.153 réussie ; même place ; un bloc de commande `/effect clear @s minecraft:water_breathing` adapté au joueur, retardé par des répéteurs et armé avant le départ : ouvrir le tchat pendant le trajet ferait perdre la vue de jeu.
- **Geste :** 1. Effet retiré à l’aller. 2. Effet retiré pendant un séjour de 30 s. 3. Un retour bouché après le passage, une autre surface connue restant ouverte.
- **À lire :** temps entre la perte et le demi-tour, `airless_seconds`, air à la sortie, `exit`.
- **Réussite :** `turned_back` à `effect_absent`, tête ressortie avec un air au-dessus de 10. Retour bouché : autre issue, statut jamais `visited` (`other_exit`).
- **Constantes mesurées :** `ICON_MAX_AGE`, `return_tries`, `detour_seconds` de `CaveLimits` et de `TripLimits` ; perte de temps réelle, à ajouter à `airless_max`.
- **Arrêt :** séjour poursuivi après la perte, ou air à 10 ou moins à la sortie. **Alors ni 10.158 ni 10.159.**

### 10.155 Poche d’air (D3)

**Sans effet** : `swim_to_pocket` refuse sous respiration aquatique. Le joueur est donc sous un plafond avec son seul air.

- **Prérequis :** 10.152 et 10.154 réussies ; site W balayé des deux côtés, à la main au besoin ; un trou dans le plafond de la galerie, à un bloc du chemin, connu de l’opérateur seul.
- **Geste :** 1. Témoins : sous respiration aquatique ; galerie de 4 blocs avec 8 s ; case de la galerie non balayée. 2. `swim_to_pocket {"to": [...]}` sur 3 blocs, puis le retour. 3. Obstacle posé après le balayage. 4. Poche noyée après le balayage.
- **À lire :** `pockets`, `air`, `turned_back`, `exit`, `breathing`, `dive_seconds`, air à chaque lecture.
- **Réussite :** témoins : `breathing_active`, `dive_too_long`, `no_known_way`, sans départ. `pocket`, air relu plein, en moins de 8 s aller et retour compris. Obstacle : retour. Poche noyée : `false_pocket`, `air_unknown` ou `pocket_unproven`, puis retour ; jamais `pocket`.
- **Constantes mesurées :** `CaveLimits` : `check_seconds`, `fill_seconds`, `margin_seconds`, `max_passages`, `max_bases` ; `AirProof` ; tenue de hauteur dans deux blocs.
- **Arrêt :** poche noyée dite prouvée, ou air à 10 ou moins au retour.

### 10.156 Fatigue de minage, puis combat tête sous l’eau (D8)

- **Prérequis :** 10.150 (icône de fatigue), 10.153 ; `fight_entity` déjà joué à terre ; site U, puis O ; respiration aquatique de 8 min ; santé pleine, armure ; arme **déjà tenue**. `breaking` : pierre du site ; `fighting` : `minecraft:drowned`, puis `minecraft:guardian`.
- **Geste :** 1. À terre : `break_block` sur une pierre, puis avec `minecraft:mining_fatigue` de niveau I et de niveau III. 2. Posé au fond : même pierre sans fatigue, puis fatigue donnée **pendant** l’appui par un bloc de commande. 3. Combat : un noyé sans trident dans l’enclos, `read_effects`, puis `fight_entity {"entity": "minecraft:drowned", "max_hits": 5, "max_seconds": 10, "immersed": true}`. 4. Témoins : sans effet et sans `offer_immersed` ; sous un plafond ; entité non permise. 5. Effet retiré pendant le combat, à 3 blocs au plus de la surface. 6. Un gardien, en dernier.
- **À lire :** `break.fatigue`, `break.immersed`, `duration`, motif ; `fight.status`, `hits`, `damage_taken`, `head_out`, `escape` ; durée de la bande de l’entité visée ; temps entre l’ordre de repli et la tête sortie.
- **Réussite :** fatigue : `mining_fatigue` avant l’appui, ou relâchement si elle apparaît. Combat : au plus cinq coups, tous sur le noyé montré, puis tête sortie dans tous les cas. Témoins : `air_unknown`, `no_retreat`, `entity_forbidden`, sans coup. Effet perdu : `breathing_lost`, repli.
- **Constantes mesurées :** `FATIGUE_SLOWDOWN`, `OFF_GROUND`, `UNDERWATER_SLOWDOWN`, `FATIGUE_EVERY` ; `ImmersedLimits` : `margin`, `gap_seconds`, `admit_seconds`, `pause` ; `PRESS_BOUND`, `DRIFT_KEPT` ; portée d’un coup sous l’eau.
- **Arrêt :** coup sans cible montrée, combat poursuivi sans repli possible, santé sous 12 points, ou `gone` dit devant une créature encore là.

### 10.157 Combat à la surface (D2)

Le joueur remonte d’abord, sans effet : la créature peut le suivre et le noyer. C’est pourquoi cette section vient après le combat immergé sous effet.

- **Prérequis :** 10.109 et 10.110 ; 10.156 réussie ; site U balayé, berge connue ; `fighting` : `minecraft:drowned`, et `minecraft:cow` pour le seul témoin.
- **Geste :** 1. Témoins : vache dans l’eau ; aucune entité visée. 2. Un noyé sans trident : `fight_entity {"entity": "minecraft:drowned", "max_hits": 5, "max_seconds": 10}`. 3. Départ avec l’air entamé. 4. Santé abaissée par commande près du seuil. 5. Un noyé à trident, à distance.
- **À lire :** `in_water`, `head_out`, `breaths`, `escape`, `damage_taken`, durée d’une lecture complète en flottant, hauteur du joueur pendant un coup.
- **Réussite :** `not_hostile` et `entity_not_targeted` sans entrée ; tête hors de l’eau entre les coups ; air bas : aucun coup avant 16 points ; santé basse : fuite vers la berge ; trident : `hurt_unseen` et fuite, jamais de poursuite.
- **Constantes mesurées :** `WaterFightLimits` : `resume_air`, `breath_seconds`, `flee_seconds`, `flee_tries`, `sight_age`, `weapon_reads` ; `HOLD_MARGIN` ; `HOSTILE` (constat).
- **Arrêt :** coup donné tête sous l’eau avec un air bas, fuite qui s’arrête dans l’eau sans maintien, ou santé sous 8 points.

### 10.158 Épave (D4)

- **Prérequis :** 10.138 non exigée ; ouverture, transfert et fermeture d’un coffre à terre déjà qualifiés (10.63) ; 10.153, 10.154 et 10.155 réussies ; site X ; le coffre est déclaré dans `chests` ; de jour ; mains vides, une case vide en barre rapide.
- **Geste :** 1. **À la main, sous effet** : ouvrir le coffre sous l’eau, lire, fermer, viser ailleurs. 2. Témoins : coffre non déclaré ; sans effet ni potion. 3. Coffre au sec, tête à l’air (`ashore`). 4. Coffre dans la poche de W (`pocket`). 5. Coffre immergé : `{"kind": "loot_wreck", "item": "minecraft:gold_ingot", "quantity": 16}`, une pile, puis trois. 6. Objet absent, inventaire plein. 7. F8 menu ouvert, à 3 blocs au plus de la surface.
- **À lire :** `structure`, `chests`, `chests_refused`, `gain`, `menu`, `menu_left_open`, `sheltered` ; `swim.chest` ; **temps réel menu ouvert**, geste par geste ; `airless_max`.
- **Réussite :** non déclaré : `chest_not_authorized`, aucune visite. Sans effet : `submerged_needs_breathing`, **aucune entrée dans l’eau**. Sinon `looted`, gain relu à terre, menu fermé en moins de 22 s. Échecs connus : menu fermé, joueur revenu, motif rendu. F8 : rien ne suit, `menu_left_open` le dit ; **le joueur ferme et ressort à la main**.
- **Constantes mesurées :** `COSTS`, `READS`, `MAX_TRANSFERS` ; `AIM_TRIES`, `OPEN_READS`, `CLOSE_READS`, `MAX_ESCAPES`, `PAUSE` de `screen_wreck.py` ; `WreckLimits` ; `WOODS`, `SHIP_PARTS`, `RUIN_IDS`, `MONUMENT_IDS` (seulement sur une vraie structure) ; bornes de `wreck_run.py` : `MAX_WRECK_ACTIONS`, `MAX_CHESTS`, `MAX_WALKS`, `MAX_STATION`, `INSIDE_STATION`, `RETURN_TRIES`, `HAND_TRIES`, `DRY_LOOKS`, `POCKET_SECONDS`, `TRIP_MARGIN`, `BANK_SECONDS`, `MAX_DRINK`.
- **Arrêt :** `stay_overrun`, menu resté ouvert, second clic, coffre non déclaré ouvert, ou gain annoncé sans objet.

### 10.159 Monument (D5)

**Dernier essai d’un but.** Il réunit tous les risques : distance, cassage sans lecture de la santé, gardiens.

- **Prérequis :** 10.153, 10.154, 10.156 et 10.158 réussies ; site Y ; pioche adaptée ; potion de 8 min ; `breaking` limitée aux blocs du site ; `fighting` : `minecraft:guardian`.
- **Geste :** 1. Témoins : trop peu de blocs lus ; sans potion ; bloc non permis. 2. `"guardians": false`, un bloc, puis deux. 3. `"guardians": true`, sans créature. 4. Fatigue donnée par commande avant le trajet. 5. Un gardien appelé près de la place. 6. **Accord distinct** : un grand gardien appelé à distance, pour la fatigue réelle.
- **À lire :** `monument`, `trips`, `potions`, `broken`, `unproven`, `left`, `fights`, `trip_end`, `gain` ; `swim.work` ; durée réelle de chaque étape face à l’annonce ; santé avant et après chaque appui.
- **Réussite :** témoins : `monument_unrecognized`, `effect_absent`, refus de permission, sans entrée dans l’eau. `collected` seulement avec le gain relu à terre. Tour complet avant tout cassage. Fatigue : `mining_fatigue`, retour. Gardien : combat, repli par le retour connu, mise au sec, puis nouveau trajet.
- **Constantes mesurées :** `AIM_SECONDS`, `PRESS_SECONDS`, `PRESS_SLACK`, `PROOF_SECONDS`, `GATHER_SECONDS`, `SWEEP_SECONDS`, `SWEEP_STEP`, `SWEEP_PITCHES`, `ADMIT_SECONDS`, `FIGHT_SECONDS`, `FIGHT_HITS`, `FIGHT_SLACK`, `ENTER_SECONDS`, `LONGEST_EFFECT` ; `NEAR`, `MIN_SEEN`, `MIN_KINDS`, `FAMILY` (seulement sur un vrai monument) ; bornes de `monument_run.py` : `MAX_MONUMENT_ACTIONS`, `MAX_MOVES`, `MAX_LOOKS`, `MAX_TRIPS`, `SAFE_MARGIN` ; `MAX_TURNS` et `PAUSE` de `screen_monument.py`.
- **Arrêt :** cassage commencé avec un gardien en vue, santé perdue pendant un appui au-delà de 6 points, étape plus longue que son annonce, ou bloc cassé deux fois.

**Jouée en partie le 2026-12-26** (vanilla 1.20.6, solo, échelle 4).

| Étape | Résultat |
| --- | --- |
| 1, 2 | Témoins conformes. Un bloc : `collected` en 29 à 38 s. L’objet remonte environ une fois sur deux : passe en surface réussie 4 fois sur 4, 59 à 73 s au total. Deux blocs voisins : 3 fois sur 3 en 35 s environ, après deux essais où un objet sur deux avait été perdu |
| 3 | Sans créature : `collected` en 38 s, tour de 8 s |
| 4 | Fatigue avant le trajet : `mining_fatigue`, sans plongée |
| 5, gardien immobile | Conforme après corrections, 2 fois sur 2 : 6 coups en 15 s, retour à la place après chaque recul, puis second trajet, bloc cassé, `collected` en 82 s ; 3 points de santé perdus. Avant : un seul coup, puis `no_retreat`, ou cible hors de portée (`not_reacquired`) |
| 5, gardien actif | **Non réussi.** Il tire dès la berge. Avec le seuil de 12 points, le but encaisse trois tirs (20 à 15 points) et entre dans l’eau, puis s’arrête `drift` : touché pendant `leave_water`, le joueur est à terre mais le trajet ne le reconnaît plus (`not_in_water` répété, 20 s perdues). Aucun combat |
| 6 | Grand gardien à distance : fatigue réelle lue, retour sans casser, `mining_fatigue`. Appelé juste avant le but : bloc cassé et `collected` en 30 s, fatigue présente à la relecture après l’essai |

**Reste :** vaincre un gardien actif, en commençant par la sortie de l’eau interrompue par un tir ; `not_ashore` au départ, environ 4 fois sur 30, inexpliqué.

### 10.160 Interruptions en action

**Jouée le 2026-12-26** (vanilla 1.20.6, solo, échelle 4), F8 et perte de focus : `read_effects` inventaire ouvert, tour des gardiens, appui de cassage. Les autres gestes ont été coupés pendant 10.153, 10.155, 10.156 et 10.157, le coffre ouvert pendant 10.158. Relâché en 0 à 13 ms, aucune entrée ensuite, `in_water` à `true` et `head_out` à `null` dans l’eau. Menu resté ouvert : `reconcile` rend `uncertain` tant que le joueur ne l’a pas fermé, puis `failed`. Coffre : ce `failed` ne dit pas si la pile cliquée a été prise ; relire l’inventaire.

- **Prérequis :** sites des sections réussies, **à 3 blocs au plus de la surface**, sous effet sauf en D3 ; une série restaurée par essai.
- **Geste :** F8, puis perte de focus, pendant : `read_effects` inventaire ouvert ; l’aller et le retour de `swim_breathing` ; `swim_to_pocket` ; un coup et un repli immergés ; le combat en surface et sa fuite ; le tour des gardiens et un appui de cassage. Ensuite `reconcile`. F8 au coffre se joue en 10.158, pendant une potion en 10.151.
- **À lire :** délai de relâchement, dernière entrée, `in_water`, `head_out`, état rendu face à l’écran.
- **Réussite :** tout est relâché, **aucune** entrée ensuite, ni retour, ni fermeture ; `in_water` à `true` et `head_out` à `null` ; la réconciliation ne fait que lire.
- **Constantes mesurées :** aucune.
- **Arrêt :** toute entrée émise après l’arrêt.

Après la procédure : reporter les valeurs mesurées dans le code (tâche distincte, avec ses tests) et dans le [tableau des constantes](eau-et-bateaux.md#constantes-à-qualifier). Une section ou une mesure non jouée de la procédure D reste « partiel : simulation seulement ».
