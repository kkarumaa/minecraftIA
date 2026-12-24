# Agir sur le monde : barre rapide et objet tenu

**Statut : interface stable (2026-12-18), lots A à D livrés ; dessin des icônes et `hold_item` joués en jeu ([10.103](execution-ecran.md#10103-procédure-à-jouer-sur-main--refaire-la-pose-10100-avec-le-dessin-des-icônes)).** Chantier « agir sur le monde », lot 1 sur 4 (barre rapide, casser, ramasser, poser). Les lots « casser » (`block_break`), « ramasser » (`collect_drops`) et « poser » (`place_block`) s’appuient sur l’[interface](#interface) ci-dessous. Suivi : [etat.md](pilotage/etat.md).

## Décisions du joueur du 2026-12-18 (lot B, simulation)

Questions closes (QB1 à QB3) ; réponses appliquées au code, **en simulation seulement** :

- **QB1 – touche numérique seulement en vue de jeu.** Confirmé : `plan_keytap` refuse toujours `key.hotbar.*` ; `select_hotbar` et `hold_item` exigent la vue de jeu prouvée (jamais sous un menu ; jamais la molette) parce que, dans un menu, la touche numérique transfère la pile survolée (Q8). Les tests `test_hotbar_select.py` (menu : aucune entrée, touches numériques refusées) et `test_hold_item.py` (`assertClean` : aucune touche numérique sous un menu) le couvrent.
- **QB2 – barre pleine : l'agent local choisit la case à libérer.** Quand mettre l'objet en main exige une case libre et que les neuf sont occupées, le moteur refuse `hotbar_full` ; la manageuse n'a rien à décider. Le refus (`reason`, rendu dans le résultat de l'étape de sous-mission) donne **le contenu des neuf cases** (« 0 minecraft:iron_sword ; 1 … ») et la suite : relancer `hold_item` avec **`free_slot`** (entier 0 à 8, paramètre facultatif ajouté à la capacité interne, protocole v1 inchangé : la capacité n'est jamais au catalogue de la manageuse). Le moteur range alors la pile de cette case dans la première case **vide** de l'inventaire principal (prise puis pose par `split_slots`, preuve par lecture complète distincte, aucun Maj + clic), puis place l'objet voulu dans la case libérée et la choisit. Cas limites : aucune case vide dans l'inventaire : `inventory_full` (refus après fermeture du menu) ; case désignée ou inventaire non lus : `hotbar_unreadable` / `inventory_unreadable` (jamais deviné) ; pile portée au curseur : jamais lâchée ; rangement non prouvé : incertain, la pile voulue n'est pas déplacée, aucun renvoi. `plan_hold` : `HoldIntent.free_slot`, `HoldPlan.evict_to`, statut `make_room` (main vide), `hotbar_summary` (texte donné à l'agent local).
- **QB3 – main vide, sans perte.** `HoldIntent.allow_empty_hand` est **vrai par défaut** (et `ScreenControl.hold_allow_empty_hand`). La main vide n'est choisie que si `block_tools.empty_hand_drops` : le bloc donne son objet à main nue d'après les tags des jars (`drops_with(..., None)` vrai, donc `requires_tool` faux) **et** il n'est pas incassable (`block_tools.unbreakable` : membre de `#minecraft:wither_immune` — bedrock, barrière, blocs de commande, portails du Bout, bloc de structure…). `requires_tool` est faux pour la bedrock (aucun tag d'outil), d'où ce second garde-fou ; sans le tag dans les données, jamais deviné : refus `no_suitable_tool`. Limite connue : la terre, le sable, le gravier… sont `mineable/shovel` sans palier, donc `requires_tool` reste inconnu (`None`) et la main vide n'est **pas** retenue pour eux (le jeu les donne à main nue, mais les données ne le disent pas : règle du code du jeu). Question ouverte **QB3b** au joueur : accepter une règle « famille pelle, hache ou houe sans palier = main vide » (vraie en vanilla sauf neige) ? Retenu en attendant : refus par défaut. Les tags de blocs viennent de `ScreenControl.tag_source` (non modifié ici).

## Objectif

Capacité générique, sans mod, sur tout client Java :

1. **lire** la barre rapide en vue de jeu : case choisie, objet et quantité de chaque case, objet tenu en main principale ;
2. **choisir une case** par sa touche effective (`key.hotbar.N` d’`options.txt`, disposition du clavier comprise), preuve par une lecture distincte ;
3. **tenir un objet** pour une intention (« tenir X », « tenir le meilleur outil pour le bloc Y »), en le ramenant au besoin de l’inventaire vers la barre par le menu d’inventaire ;
4. **choisir l’outil** adapté à un bloc d’après les tags des jars.

Par défaut, aucune session n’autorise à casser ni à poser ; choisir une case et tenir un objet ne modifient pas le monde.

## Principes

- **Jamais deviné.** Une case illisible (HUD masqué par F1, menu ouvert, F3 qui recouvre la barre, échelle ou pack de ressources non qualifié, objet sans gabarit) est inconnue ; un objet tenu inconnu n’est jamais pris pour une main vide ni pour l’objet voulu.
- **Touche numérique seulement en vue de jeu.** La décision Q8 du joueur écarte le *transfert* par touche numérique (dans un menu, la touche déplace la pile survolée). La sélection d’une case en vue de jeu est un autre geste : elle est admise **uniquement** quand la vue de jeu est prouvée sur une trame récente, jamais sous un menu. Interprétation prudente consignée comme question au joueur.
- **Pas de molette** : son sens et son pas dépendent des réglages et du nombre de crans perçus ; une touche par case est déterministe.
- **Données du jeu lues, pas écrites à la main** : familles d’outils et paliers viennent des tags des jars (vanilla et mods), comme les recettes ([fabrication-cuisson.md](fabrication-cuisson.md)). Ce que les données ne disent pas (un bloc qui ne donne rien sans outil, alors qu’aucun palier n’est exigé) reste inconnu.

## Interface

Stable : les ajouts futurs sont facultatifs et rétrocompatibles. Les noms ci-dessous sont ceux du code.

### 1. Outil adapté à un bloc — `minecraftia.block_tools` (pur)

```python
@dataclass(frozen=True)
class BlockTags:
    blocks: Mapping[str, frozenset[str]]  # tag de bloc « ns:chemin » -> identifiants de blocs (tags imbriqués résolus)
    items: Mapping[str, frozenset[str]]   # tag d'objet « ns:chemin » -> identifiants d'objets (résolus)
    sources: tuple[str, ...] = ()         # jars lus (noms de fichiers seulement)

TIERS = ("wooden", "stone", "iron", "diamond", "netherite")  # ordre vanilla ; « golden » vaut « wooden »

@dataclass(frozen=True)
class ToolRequirement:
    block: str                      # « minecraft:stone »
    known: bool                     # le bloc apparaît dans au moins un tag lu (sinon tout est inconnu)
    tool_kinds: tuple[str, ...]     # familles qui accélèrent : « pickaxe », « axe », « shovel », « hoe », « sword »…
    min_tier: str | None            # palier minimal exigé (needs_*_tool / incorrect_for_*_tool), None = aucun lu
    requires_tool: bool | None      # True : sans outil adapté, rien n'est obtenu ; False : prouvé non requis ;
                                    # None : non dit par les données (cas général d'un bloc mineable sans palier)
    evidence: tuple[str, ...] = ()  # tags qui fondent la réponse

def tool_for_block(block: str, tags: BlockTags) -> ToolRequirement
def tool_kind(item: str, tags: BlockTags) -> str | None      # famille d'un objet outil, None si non outil ou inconnu
def tool_tier(item: str, tags: BlockTags) -> str | None      # palier d'un outil, None si inconnu (outil de mod)
def drops_with(requirement: ToolRequirement, item: str | None, tags: BlockTags) -> bool | None
    # l'objet du bloc est-il obtenu en le cassant avec ``item`` (None = main vide) ? None = inconnu
def rank_tools(requirement: ToolRequirement, items: Iterable[str], tags: BlockTags) -> tuple[str, ...]
    # parmi ``items``, ceux qui conviennent (famille qui accélère, palier suffisant), le meilleur d'abord ;
    # un outil de palier inconnu vient après ceux de palier connu ; vide si aucun ne convient
```

Lecture des tags — `runtime/tag_files.py` (plateforme, lecture seule, même source que le lecteur de recettes) :

```python
def read_block_tags(client_jar, instance_dir=None) -> BlockTags   # jar client + jars de mods ; Uncertain si illisible
def cached(instance_dir=None, version=None, *, client_jar=None) -> BlockTags
```

Dossiers lus : `data/<ns>/tags/blocks/` et `tags/items/` (jusqu’à 1.20.6) ou `tags/block/` et `tags/item/` (1.21+) ; `replace` respecté, références `#ns:tag` résolues, entrées `{"id", "required": false}` admises. Tags utiles : `mineable/<famille>`, `needs_<palier>_tool`, `incorrect_for_<palier>_tool` (1.20.5+), tags d’objets d’outils (`pickaxes`, `axes`… quand la version les fournit). À défaut de tag d’objet, la famille et le palier d’un objet **vanilla** se déduisent de son identifiant (`minecraft:<palier>_<famille>`), marqué ainsi dans `evidence` ; un objet de mod sans tag reste inconnu.

### 2. Lecture de la barre rapide — `minecraftia.hotbar` (pur)

```python
@dataclass(frozen=True)
class HotbarSlot:
    index: int                    # 0..8, de gauche à droite
    item: Field[str | None]       # « ns:objet » ; valeur None valide = case vide ; qualité non OK = inconnu
    count: Field[int | None]      # None valide = case vide ; 1 pour une pile sans chiffre

@dataclass(frozen=True)
class HotbarReading:
    selected: Field[int]          # case choisie (repère de sélection), 0..8
    slots: tuple[HotbarSlot, ...] # toujours 9 cases
    main_hand: Field[str | None]  # objet de la case choisie ; None valide = main vide
    problems: tuple[Problem, ...] = ()

    def find(self, item: str) -> tuple[int, ...]   # cases dont l'objet est identifié à ``item``
    def empty_slots(self) -> tuple[int, ...]       # cases prouvées vides

def read_hotbar(frame, scale, *, captured_at, style=HudStyle(), icons=None, ink=(), font=None,
                menu_style=DEFAULT_MENU_STYLE) -> HotbarReading  # font : chiffres des quantités (sinon inconnues)
```

Publication (ajouts) : `ScreenRead.hotbar: HotbarReading | None` et `WorldReading.hotbar: HotbarReading | None` (`None` hors vue de jeu). Sous un menu, les cases de la barre restent celles du menu (`menu_roles`, rôle `player_hotbar`). `WorldReading.empty_hands` est inchangé.

### 3. Choisir une case — capacité interne `select_hotbar`

- Moteur : `INTERNAL_RULES["select_hotbar"] = {"slot": integer(0, 8)}`, appelée par `Engine.propose("select_hotbar", {"slot": n}, observation, internal=True)`. Interne, comme `walk_segment` : jamais au catalogue de la manageuse (protocole v1 inchangé).
- Plan : `screen_input.plan_hotbar_select(profile, slot, *, limits)` — une impulsion du raccourci effectif `key.hotbar.<slot+1>` (portée « monde »). `plan_keytap` continue de refuser toute touche `key.hotbar.*` (Q8).
- Préconditions : vue de jeu prouvée (aucun menu), lecture ≤ âge maximal, case choisie lue, raccourci résolu, aucune pile portée. Si la case est déjà choisie : aucun appui (effet déjà présent).
- Preuve : lecture distincte postérieure, `hotbar.selected == slot`. Réconciliation : relire ; case attendue = fait ; ancienne case = absent (on peut proposer à nouveau) ; autre case ou illisible = incertain, suspension, aucun renvoi automatique.

### 4. Tenir un objet — capacité interne `hold_item` et planificateur pur

```python
# minecraftia.hotbar (pur)
@dataclass(frozen=True)
class HoldIntent:
    item: str | None = None        # tenir cet objet
    for_block: str | None = None   # ou le meilleur outil pour ce bloc (block_tools)
    allow_empty_hand: bool = False # pour for_block : main vide acceptable si aucun outil ne convient

@dataclass(frozen=True)
class HoldPlan:
    status: str    # "held" (déjà en main), "select", "from_inventory", "empty_hand", "unavailable", "unknown"
    item: str | None
    slot: int | None               # case de la barre à choisir (select / from_inventory)
    source: int | None = None      # from_inventory : indice de la case dans le menu d'inventaire (rôle player_main)
    reason: str = ""

def plan_hold(intent: HoldIntent, hotbar: HotbarReading, tags: BlockTags | None = None,
              inventory: MenuReading | None = None) -> HoldPlan
```

- Identité des objets de la barre : en vue de jeu, le fond translucide rend la plupart des icônes non identifiables (voir l’état du lot B). Quand l’objet voulu n’est pas trouvé dans la barre lue en vue de jeu et que des cases y restent inconnues, `hold_item` ouvre le menu d’inventaire et lit la barre dans ses cases (`player_hotbar`, fond opaque) avant de conclure.
- Moteur : `INTERNAL_RULES["hold_item"] = {"item": objet (facultatif), "for_block": bloc (facultatif), "free_slot": 0..8 (facultatif)}` — exactement l’un de `item` et `for_block`.
- Déroulé du backend écran : objet déjà en main → rien ; dans la barre → `select_hotbar` ; sinon ouverture du menu d’inventaire (`key.inventory`), lecture garée, **prise** de la pile entière dans l’inventaire principal puis **pose** dans une case vide de la barre (par `split_slots` : clics gauches gardés, pile entière vers la case `37 + n`, preuve par lecture distincte ; `pickup_stack`/`place_stack` n’acceptent que le coffre ; pas de Maj + clic, qui équiperait une armure ou un bouclier), fermeture, puis `select_hotbar`. Case de destination : la case choisie si elle est vide, sinon la première case vide de la barre. Barre pleine : refus `hotbar_full` sauf `free_slot` désignée par l’agent local (rangement de sa pile dans l’inventaire principal, voir plus haut). Dans le menu d’inventaire, la case `n` de la barre est l’indice `37 + n` (`menu_roles`).
- Chantier « Casser, outils et récolte » (2026-12-18) : une barre lue en entier sans l'objet, ou sans outil adapté au bloc (`for_block`), ne suffit plus pour refuser : l'inventaire principal n'étant pas lu, le plan rend `unknown` / `inventory_needed`, le menu d'inventaire est ouvert et lu, puis le plan est refait (`item_not_found` ou `no_suitable_tool` seulement inventaire lu, menu refermé). Un bloc sans famille d'outil (verre) garde la main vide sans ouvrir l'inventaire.
- Motifs de refus (sans entrée) : `item_not_found`, `no_suitable_tool`, `tool_unknown` (données insuffisantes), `hotbar_unreadable`, `hotbar_full` (le choix de la case à libérer revient à l'agent local : `free_slot`), `inventory_full`, `inventory_unreadable`, plus ceux du moteur.
- Paramètre facultatif `free_slot` (0 à 8) : barre pleine, la case désignée est libérée dans l'inventaire principal avant de tenir l'objet (voir « Décisions du joueur » ci-dessus).
- **Relance par l'agent local (`hotbar_full`, 2026-12-18, simulation)** : `ManagedSession.hotbar_full_retry` lit le refus (`hotbar.parse_hotbar_refusal`, texte de `hotbar_summary`), calcule les cases candidates (`free_slot_candidates` : objet identifié, ni l'objet voulu, ni une case déjà essayée, ni un outil ou objet utilitaire quand l'étape vise un bloc), demande au modèle local d'en choisir une (`decide`, capacité restreinte à `free_slot`) et valide la réponse. Hors candidates, erreur ou pas de modèle : règle déterministe `default_free_slot` (objet non utilitaire d'abord, puis la case de plus grand numéro). `delegate_hold` relance ensuite `hold_item` avec `free_slot`, par le circuit ordinaire (lecture neuve, `Engine.propose`, preuve distincte). Borné par `MAX_LOCAL_ATTEMPTS` (3, premier essai compris), jamais deux fois la même case. Aucune relance sans candidate, case illisible, ou `inventory_full` : le refus est rendu tel quel. Branché dans `delegate_steps` (champ additif `free_slot` dans `failed_attempts`, `local_agent.source` `model` ou `rule`). Le refus est **structuré** (additif) : l'exception de `ScreenControl` porte `hotbar` (`reason`, `slots` : objet, `None` si vide, `"unknown"` si illisible, `selected`), relayé par l'engine en champ additif `hotbar` du résultat refusé ; le texte est inchangé et `parse_hotbar_refusal` ne sert que si le champ manque. `hold_item` reste interne (jamais une étape publique) : la relance est branchée sur `goal_performer` (but de sous-mission), chaque relance étant une requête durable `<sous-mission>#<n>` ; `delegate_steps` garde le même mécanisme pour un résultat portant `hold_item`.

### 5. Ce que les autres lots consomment

| Lot | Utilise |
| --- | --- |
| Casser (`block_break`) | `tool_for_block`, `drops_with`, `hold_item {"for_block"}`, `WorldReading.hotbar.main_hand` pour vérifier l’outil tenu juste avant de casser |
| Poser (`place_block`) | `hold_item {"item"}`, `hotbar.main_hand` et `slots[i].count` pour prouver la pose (quantité −1) |
| Ramasser (`collect_drops`) | `HotbarReading.slots` (quantités avant/après) en complément de l’inventaire |

## Mesures en jeu à faire plus tard (sur `main`)

1. Quantités et identité des neuf cases en vue de jeu à l’échelle 4, puis 3 et 2 (cases translucides sur le monde : fond variable).
2. Délai entre l’appui `key.hotbar.N` et le repère de sélection déplacé (constante `HOTBAR_SETTLE`, à qualifier).
3. Raccourcis `key.hotbar.N` rebindés et disposition AZERTY (scancode de la rangée des chiffres).
4. Ouverture du menu d’inventaire par `key.inventory`, Maj + clic de l’inventaire principal vers la barre, fermeture.
5. Tags lus sur le jar vanilla 1.20.6 et sur le client Forge 1.20.1 (outils de mods) ; comparaison avec le comportement réel pour quelques blocs (pierre à la main, minerai de fer à la pioche en bois).
6. Nom de l’objet tenu affiché au-dessus de la barre après un changement de case : non utilisé (non qualifié).

## État du lot A (outils)

**Simulation seulement.** `minecraftia.block_tools` (pur) et `runtime/tag_files.py` (lecture des jars, mêmes découverte et bornes que `recipe_files`) respectent l’interface §1 ; tests : `tests/test_block_tools.py`, `tests/test_tag_files.py` (jars fictifs). Précisions : un palier tiré de `incorrect_for_*` n’est retenu que si le bloc figure dans l’un de ces tags (sinon la pierre ou la terre auraient un palier « bois » et `requires_tool` vrai à tort) ; le palier d’un outil se déduit de l’identifiant `minecraft:<palier>_<famille>` seulement (les tags d’objets d’outils mélangent les paliers), un outil de mod garde un palier inconnu ; les documents conditionnels (`forge:conditions`…) sont ignorés ; les tags d’outils sous `tools/` (par ex. `forge:tools/pickaxes`) sont admis comme familles. Lecture réelle du jar 1.20.6 faite en lecture seule (structure et quelques blocs) ; mesures en jeu et jars de mods réels : non faits.

## État du lot C (select_hotbar)

**Simulation seulement.** Capacité interne `select_hotbar` (`slot` 0..8) : `screen_input.plan_hotbar_select` (impulsion de `key.hotbar.<slot+1>` résolue dans le profil, jamais de défaut supposé, refus si lié au bouton gauche ; `plan_keytap` refuse toujours `key.hotbar.*`), `INTERNAL_RULES` et `INTERNAL_EVIDENCE` du moteur (plan : vue de jeu exigée ; vérification : position et caméra inchangées), fiche `SHEETS["select_hotbar"]` (catégorie `internal`), exécution par `ScreenControl` (`INTERNAL_QUALIFIED`, délai `HOTBAR_SETTLE` = 0,05 s à qualifier, preuve par `hud.selected` d'une lecture distincte postérieure à l'appui). Case déjà choisie : aucune entrée, effet prouvé par la lecture. Écart constaté : le moteur n'a pas d'état « absent » qui libère l'attente ; l'ancienne case, une autre case et une lecture illisible laissent toutes l'effet en attente (aucun renvoi), seul le motif diffère. Tests : `tests/test_hotbar_select.py`. Non fait : qualification en jeu (rangée des chiffres AZERTY, délai réel).

## État du lot B (lecture)

Lecture de la barre rapide implémentée dans `minecraftia.hotbar` (`read_hotbar`, `HotbarReading`, `HotbarSlot`), **en simulation seulement** ; publiée en ajout sur `ScreenRead.hotbar` et `WorldReading.hotbar` (`None` hors vue de jeu, exclue de `jsonable` et de `to_engine` : le protocole v1 ne l'expose pas). Géométrie, repère de sélection, preuve de case vide et recouvrement par F3 : ceux de `read_hud` (`HudStyle`), appliqués aux neuf cases. Quantité : lecture des chiffres des menus (`screen_menus`), police et style de menu passés en arguments facultatifs ajoutés à la fin de la signature (`font=None`, `menu_style`) ; sans police, la quantité d'une case occupée reste inconnue.

- **Fond translucide** : l'empreinte d'icône est un hachage exact des pixels ; les texels transparents d'un objet laissent voir le monde, donc une icône apprise dans un menu ne correspond pas dans la barre : la case reste inconnue (jamais devinée ni prise pour vide). L'identification n'est opérante que pour des icônes opaques ou par le **dessin** de l'objet (point suivant) : **à qualifier**.
- **Dessin de l'objet** (essai 10.100 : bloc rendu en 3D, `held_unknown`) : en plus de l'empreinte, la calibration mémorise le dessin de chaque objet identifié dans un menu ; la barre compare alors, exactement, les seuls pixels d'objet appris (fond ignoré). Voir [observation-ecran.md](observation-ecran.md), « Dessin de l'objet ». Un objet jamais passé par un menu de l'inventaire ou d'un coffre (lecture identifiée, curseur vide) reste inconnu en vue de jeu : pour une bûche apprise avant ce changement (empreinte seule), il faut une lecture du menu d'inventaire où elle est identifiée, une fois, à cette échelle et avec ce profil. **À qualifier en jeu** (échelle 4, 1.20.6).
- Constantes non mesurées, **à qualifier** : cadre de 18 px des chiffres (`count_top` = 10) et neutralisation du pourtour (`bevel=True`) transposés des menus à la barre ; zone de l'ombre de la quantité par rapport aux contours de la case ; ordre de dessin (repère de sélection sous les objets) ; chiffres de quantité de la case voisine dans la marge de recouvrement de F3 (couleur 252 des chiffres contre 221 de F3 : jamais confondus en théorie, à vérifier en jeu).
- Limite connue : à l'échelle 1, aucune case n'est prouvée vide (comme `read_hud`).

## État du lot D (hold_item)

**Simulation seulement.** `minecraftia.hotbar.plan_hold` (pur : `HoldIntent`, `HoldPlan`, statuts `held`, `select`, `from_inventory`, `empty_hand`, `unavailable`, `unknown`) et capacité interne `hold_item` (`INTERNAL_RULES`/`INTERNAL_EVIDENCE`, fiche `SHEETS["hold_item"]` catégorie `internal`, `INTERNAL_QUALIFIED`, `SESSION_QUALIFICATION`). Jamais au catalogue de la manageuse ; protocole v1, configuration et mémoire inchangés. Tests : `tests/test_hold_plan.py` (pur) et `tests/test_hold_item.py` (backend simulé).

- **Déroulé du backend** (`ScreenControl._hold_item`) : `plan_hold` sur la barre lue en vue de jeu ; `held` : aucune entrée ; `select` : `key.hotbar.N` ; sinon, si des cases de la barre sont inconnues, `key.inventory` (planificateur, plan `open_inventory`), lecture garée de l'inventaire (`Batch.read_parked`, point de stationnement de l'inventaire accepté tel quel), nouveau `plan_hold(..., inventory=menu)`, éventuelle prise-pose de la pile entière, Échap (plan `close`) avec preuve du retour en vue de jeu, puis `key.hotbar.N` si la case n'est pas déjà choisie. Preuve finale par `effect_proven` : `hud.selected` = case prévue et, si `hotbar.main_hand` est identifié, objet concordant (sinon l'identité vient de la lecture du menu ou de la barre qui a fondé le plan).
- **Écart à la consigne** : la prise puis la pose de la pile utilisent `split_slots(source, quantité de la pile, (37 + case,))` (clic gauche gardé sur la source puis sur la destination, preuve par lecture complète distincte, nettoyage borné) et non `pickup_slot`/`place_slot` : ceux-ci passent par le chemin du coffre (`prepare_stack`, `verify_pickup`, stationnement de `screen_reader`) qui n'accepte que `Interface.CHEST`. `split_slots` accepte déjà l'inventaire du joueur (rôles `player_main`/`player_hotbar`), sans Maj + clic ni touche numérique.
- **Écarts d'interface** : (1) `allow_empty_hand` n'est pas un paramètre de la capacité (les deux seuls paramètres de `INTERNAL_RULES` sont `item` et `for_block`) : l'attribut `ScreenControl.hold_allow_empty_hand` (faux par défaut) le porte ; (2) un bloc absent de tous les tags lus donne `unknown`/`tool_unknown` (données insuffisantes) ; (3) `Action.kind` porte le bloc de `for_block` ; (4) tags : `ScreenControl.tag_source` (appelable) sinon `tag_files.cached(instance_dir, version)`, comme les recettes ; illisibles : `tool_unknown`.
- **Refus et incertitude** : tout refus avant entrée est un `InputRefused` au motif de la doc (`not_world_view`, `hotbar_unreadable`, `item_not_found`, `no_suitable_tool`, `tool_unknown`, `hotbar_full`, `unknown_binding`…). Un refus après lecture de l'inventaire (`hotbar_full`, `item_not_found`…) ferme d'abord le menu ouvert ; la fermeture non prouvée donne `Uncertain`. Une pile portée n'est jamais lâchée : `carried_stack`, menu laissé au joueur, aucun Échap. Toute entrée émise sans preuve (inventaire non prouvé ouvert, déplacement non prouvé, fermeture non prouvée, case non prouvée) : `Uncertain`, aucun renvoi, aucun Échap en vue de jeu (il ouvrirait la pause).
- **Constantes à qualifier** : `INVENTORY_SETTLE` = 0,15 s (entre `key.inventory` et la lecture qui prouve l'ouverture), `HOLD_CLOSE_SETTLE` = 0,10 s (entre Échap et la lecture qui prouve le retour en vue de jeu), `HOTBAR_SETTLE` (lot C) ; point de stationnement de l'inventaire ; identité des icônes de la barre en vue de jeu (fond translucide : lot B) ; tags des jars vanilla 1.20.6 et Forge 1.20.1.
- **Non fait** : qualification en jeu, `Maj + clic`. Fait depuis (2026-12-18, simulation) : libération d’une case occupée désignée par l’agent local (`free_slot`) et main vide par défaut sous conditions (voir « Décisions du joueur »).
