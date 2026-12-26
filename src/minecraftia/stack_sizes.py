"""Taille maximale de pile des objets, par version du jeu : table vanilla qualifiée et tailles apprises en jeu.

Deux sources, dans cet ordre d'usage (décision du joueur, 2026-12-17, qui remplace la règle du 2026-12-14) :

1. un **maximum prouvé** par l'observation du jeu (``StackKnowledge.observe_change``), par objet, pour la session ;
2. la valeur de ``QUALIFIED`` (raccourci : table écrite à la main, relue, versionnée ici, qualifiée en jeu) ;
3. à défaut, la **borne basse** observée (une case lue à N objets prouve une pile d'au moins N ; ``1`` sans
   observation) : une hypothèse prudente pour les prédictions de place, jamais un maximum.

La table vanilla (``_TABLES``) ne sert qu'à ``QUALIFIED`` : une valeur n'est utilisée qu'après qualification en jeu
(elle doit figurer aussi dans ``QUALIFIED``) ; un objet absent de la table, ou une version non couverte, n'a aucune
valeur implicite (le 64 n'est pas un défaut). Les tailles apprises viennent **seulement** de lectures du jeu (jamais
de la mémoire SQLite ni d'une supposition), vivent dans le processus de la session et repartent de zéro avec elle, sauf
``QUALIFIED`` ; elles valent pour un objet vanilla comme pour un objet moddé.

Preuve d'un maximum (``observe_change``) : voir sa docstring. Une lecture contredisant un maximum prouvé (case plus
grande) l'oublie et laisse la prudence jouer (borne basse) ; il en va de même pour une valeur de ``QUALIFIED``.

Qualifier une valeur de ``QUALIFIED`` : voir la procédure dans ``docs/execution-ecran.md`` (section 10.51) ; ajouter
l'entrée avec un commentaire de provenance (version, échelle, date, preuve). Tailles apprises :
``docs/fabrication-cuisson.md``.
"""

from __future__ import annotations

TABLE_VERSION = "1.20.6"  # version de référence de la relecture ; autres versions dans ``_TABLES``

_WOODS = ("oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry", "bamboo")
_COLORS = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan",
           "purple", "blue", "brown", "green", "red", "black")
_TOOL_MATERIALS = ("wooden", "stone", "iron", "golden", "diamond", "netherite")
_TOOL_KINDS = ("sword", "pickaxe", "axe", "shovel", "hoe")
_ARMOR_MATERIALS = ("leather", "chainmail", "iron", "golden", "diamond", "netherite")
_ARMOR_KINDS = ("helmet", "chestplate", "leggings", "boots")


def _ids(*names):
    return frozenset(f"minecraft:{name}" for name in names)


_STACK_1 = _ids(
    *(f"{m}_{k}" for m in _TOOL_MATERIALS for k in _TOOL_KINDS),
    *(f"{m}_{k}" for m in _ARMOR_MATERIALS for k in _ARMOR_KINDS),
    "turtle_helmet", "elytra", "shield", "bow", "crossbow", "trident", "fishing_rod", "carrot_on_a_stick",
    "warped_fungus_on_a_stick", "flint_and_steel", "shears", "brush", "spyglass", "wolf_armor",
    "saddle", "leather_horse_armor", "iron_horse_armor", "golden_horse_armor", "diamond_horse_armor",
    "water_bucket", "lava_bucket", "milk_bucket", "powder_snow_bucket", "cod_bucket", "salmon_bucket",
    "pufferfish_bucket", "tropical_fish_bucket", "axolotl_bucket", "tadpole_bucket",
    "potion", "splash_potion", "lingering_potion",
    *(f"{c}_bed" for c in _COLORS),
    "cake", "mushroom_stew", "rabbit_stew", "beetroot_soup", "suspicious_stew",
    "totem_of_undying", "writable_book", "enchanted_book",
    "shulker_box", *(f"{c}_shulker_box" for c in _COLORS),
    "minecart", "chest_minecart", "furnace_minecart", "hopper_minecart", "tnt_minecart", "command_block_minecart",
    *(f"{w}_boat" for w in _WOODS if w != "bamboo"), *(f"{w}_chest_boat" for w in _WOODS if w != "bamboo"),
    "bamboo_raft", "bamboo_chest_raft",
    "music_disc_13", "music_disc_cat", "music_disc_blocks", "music_disc_chirp", "music_disc_far", "music_disc_mall",
    "music_disc_mellohi", "music_disc_stal", "music_disc_strad", "music_disc_ward", "music_disc_11",
    "music_disc_wait", "music_disc_otherside", "music_disc_5", "music_disc_pigstep",
)

_STACK_16 = _ids(
    "bucket", "ender_pearl", "egg", "snowball", "honey_bottle", "armor_stand",
    *(f"{w}_sign" for w in _WOODS), "crimson_sign", "warped_sign",
    *(f"{w}_hanging_sign" for w in _WOODS), "crimson_hanging_sign", "warped_hanging_sign",
    *(f"{c}_banner" for c in _COLORS),
)

# Liste fermée : seuls ces identifiants valent 64 ; tout autre identifiant n'est pas couvert.
_STACK_64 = _ids(
    "stone", "cobblestone", "deepslate", "cobbled_deepslate", "dirt", "grass_block", "sand", "gravel", "obsidian",
    "netherrack", "glass", "tnt", "cobweb",
    *(f"{w}_planks" for w in _WOODS), *(f"{w}_log" for w in _WOODS if w != "bamboo"), "bamboo_block",
    "coal", "charcoal", "iron_ingot", "gold_ingot", "copper_ingot", "netherite_ingot", "netherite_scrap",
    "raw_iron", "raw_gold", "raw_copper", "diamond", "emerald", "lapis_lazuli", "redstone", "quartz",
    "amethyst_shard", "iron_nugget", "gold_nugget", "nether_star",
    "coal_ore", "iron_ore", "gold_ore", "copper_ore", "diamond_ore", "emerald_ore", "lapis_ore", "redstone_ore",
    "deepslate_coal_ore", "deepslate_iron_ore", "deepslate_gold_ore", "deepslate_copper_ore",
    "deepslate_diamond_ore", "deepslate_emerald_ore", "deepslate_lapis_ore", "deepslate_redstone_ore",
    "coal_block", "iron_block", "gold_block", "copper_block", "diamond_block", "emerald_block", "lapis_block",
    "redstone_block", "netherite_block",
    "stick", "string", "feather", "leather", "bone", "bone_meal", "gunpowder", "flint", "clay_ball", "slime_ball",
    "blaze_rod", "blaze_powder", "ender_eye", "ghast_tear", "paper", "book", "sugar", "glass_bottle",
    "experience_bottle", "arrow", "name_tag", "lead", "compass", "clock", "firework_rocket",
    "wheat", "wheat_seeds", "bread", "apple", "carrot", "potato", "baked_potato", "beetroot", "golden_apple",
    "enchanted_golden_apple", "golden_carrot", "beef", "cooked_beef", "porkchop", "cooked_porkchop", "chicken",
    "cooked_chicken", "mutton", "cooked_mutton", "rabbit", "cooked_rabbit", "cod", "cooked_cod", "salmon",
    "cooked_salmon", "rotten_flesh", "spider_eye", "melon_slice", "pumpkin_pie", "cookie", "dried_kelp",
    "torch", "redstone_torch", "ladder", "rail", "powered_rail", "lever", "crafting_table", "furnace", "chest",
    "barrel", "hopper", "dispenser", "dropper", "piston", "sticky_piston", "observer", "anvil", "ender_chest",
)

# Objets de la table absents de la 1.20.1 : relevé le 2026-12-14 en comparant la table aux modèles d'objets
# (``assets/minecraft/models/item/``) du jar client 1.20.1 ; ``wolf_armor`` n'apparaît qu'en 1.20.5.
_ABSENT_1_20_1 = _ids("wolf_armor")

_TABLE_1_20_6 = {**dict.fromkeys(sorted(_STACK_1), 1), **dict.fromkeys(sorted(_STACK_16), 16),
                 **dict.fromkeys(sorted(_STACK_64), 64)}

# Table par version : objet -> taille maximale. Un objet absent n'est pas couvert. La 1.20.1 reprend les valeurs
# relues pour la 1.20.6 (aucun changement de taille connu entre les deux pour ces objets), sans les objets qu'elle
# ne connaît pas ; ces valeurs ne servent qu'après qualification en jeu (``QUALIFIED``), comme pour la 1.20.6.
_TABLES: dict[str, dict[str, int]] = {
    "1.20.6": _TABLE_1_20_6,
    "1.20.1": {item: size for item, size in _TABLE_1_20_6.items() if item not in _ABSENT_1_20_1},
}

# Valeurs qualifiées en jeu, par version : seules celles-ci sont utilisées. Vide au départ. Une entrée par objet,
# avec un commentaire de provenance (version, échelle, date, preuve). Exemple de forme (non qualifié) :
#     "minecraft:iron_ingot": 64,  # 1.20.6, échelle 4, 2026-MM-JJ, pile pleine lue dans MinecraftIA-Qualification
QUALIFIED: dict[str, dict[str, int]] = {
    # Qualifié le 2026-12-14, Minecraft Java 1.20.6 vanilla solo (FTB), échelle 4, monde de qualification :
    # pile pleine lue à cette quantité, un objet de plus donné par /give arrivé dans une autre case
    # (docs/execution-ecran.md, section 10.52).
    "1.20.6": {
        "minecraft:iron_ingot": 64, "minecraft:coal": 64, "minecraft:torch": 64,
        "minecraft:ender_pearl": 16, "minecraft:bucket": 16, "minecraft:snowball": 16,
        "minecraft:water_bucket": 1,
        # 2026-12-26, même version, même échelle, monde de qualification Nature : même preuve, inventaire complet lu
        # (butin d'épave et de monument, pêche ; docs/execution-ecran.md, section 10.158).
        "minecraft:gold_ingot": 64, "minecraft:emerald": 64, "minecraft:lapis_lazuli": 64, "minecraft:diamond": 64,
        "minecraft:iron_nugget": 64, "minecraft:gold_nugget": 64, "minecraft:paper": 64, "minecraft:wheat": 64,
        "minecraft:carrot": 64, "minecraft:potato": 64, "minecraft:feather": 64, "minecraft:book": 64,
        "minecraft:rotten_flesh": 64, "minecraft:leather": 64, "minecraft:gunpowder": 64, "minecraft:string": 64,
        "minecraft:cod": 64, "minecraft:salmon": 64, "minecraft:bone": 64,
        "minecraft:glass_bottle": 64, "minecraft:potion": 1, "minecraft:oak_boat": 1,
        "minecraft:fishing_rod": 1,
    },
    # Qualifié le 2026-12-14, Minecraft Java 1.20.1, Forge 47.4.16 solo (FTB, instance du joueur), échelle 4, monde
    # de qualification moddé : même preuve, pile pleine lue à cette quantité, un objet de plus par /give arrivé dans
    # la barre d'action (docs/execution-ecran.md, section 10.58).
    "1.20.1": {
        "minecraft:iron_ingot": 64, "minecraft:coal": 64, "minecraft:torch": 64,
        "minecraft:ender_pearl": 16, "minecraft:bucket": 16, "minecraft:snowball": 16,
        "minecraft:water_bucket": 1,
    },
}


def table_value(item, version):
    """Valeur de la table (qualifiée ou non) ; ``None`` si la version ou l'objet n'est pas couvert."""
    table = _TABLES.get(version) if isinstance(version, str) else None
    return table.get(item) if table is not None and isinstance(item, str) else None


def stack_limit(item, version):
    """Taille maximale de pile de ``item`` pour ``version``, **seulement** si elle est dans la table et qualifiée en
    jeu ; sinon ``None`` (le moteur garde sa règle actuelle : plus grande pile vue)."""
    value = table_value(item, version)
    if value is None:
        return None
    qualified = QUALIFIED.get(version, {}).get(item)
    return value if qualified == value else None


def confirms_table(item, version, full_count):
    """Aide d'opérateur : vrai si ``full_count`` (quantité lue d'une pile pleine, preuve en jeu) égale la valeur de la
    table, donc si l'entrée peut être ajoutée à ``QUALIFIED``. Ne modifie rien."""
    value = table_value(item, version)
    return value is not None and type(full_count) is int and full_count == value



# ---------------------------------------------------------------------------------------------------
# Tailles apprises en jeu (E8.5, décision du 2026-12-17)
# ---------------------------------------------------------------------------------------------------

def _cell(cell):
    """``(objet, quantité)`` d'une case lue et identifiée, sinon ``None`` (vide, non lue, non identifiée)."""
    if (isinstance(cell, tuple) and len(cell) == 2 and isinstance(cell[0], str) and type(cell[1]) is int
            and cell[1] >= 1):
        return cell
    return None


class StackKnowledge:
    """Tailles de pile apprises par l'observation du jeu, pour la session (le processus), par ``(version, objet)``.

    - ``lower`` : **borne basse** : la plus grande quantité lue dans une case de l'objet (``observe``) ;
    - ``proven`` : **maximum prouvé** par un débordement lu (``observe_change``) ;
    - ``limit`` : maximum utilisable : prouvé, sinon ``QUALIFIED`` (sauf valeur contredite par une lecture), sinon
      ``None`` ;
    - ``assumed`` : ``limit``, sinon la borne basse (``1`` sans observation) : l'hypothèse **prudente** des
      prédictions de place (un maximum réel n'est jamais inférieur à une quantité lue).

    Rien n'est persisté : un nouvel objet repart de zéro. Les lectures qui l'alimentent doivent être exactes (cases
    identifiées) ; une case non lue ou non identifiée est ignorée par ``observe`` et interdit toute preuve."""

    def __init__(self):
        self._lower, self._proven, self._doubted = {}, {}, set()

    def lower(self, item, version):
        return self._lower.get((version, item), 0)

    def proven(self, item, version):
        return self._proven.get((version, item))

    def doubted(self, item, version):
        """Vrai si une lecture a contredit la valeur de ``QUALIFIED`` ou un maximum prouvé de l'objet."""
        return (version, item) in self._doubted

    def limit(self, item, version):
        proven = self._proven.get((version, item))
        if proven is not None:
            return proven
        return None if (version, item) in self._doubted else stack_limit(item, version)

    def assumed(self, item, version):
        known = self.limit(item, version)
        return known if known is not None else max(1, self.lower(item, version))

    def snapshot(self):
        """Contenu appris (pour un compte rendu) : ``{"lower": {...}, "proven": {...}}`` par ``version:objet``."""
        key = "{}:{}".format
        return {"lower": {key(*k): v for k, v in sorted(self._lower.items(), key=str)},
                "proven": {key(*k): v for k, v in sorted(self._proven.items(), key=str)}}

    def forget(self, item, version):
        """Oublie le maximum prouvé de l'objet et écarte la valeur de ``QUALIFIED`` : prudence (borne basse)."""
        self._proven.pop((version, item), None)
        self._doubted.add((version, item))

    def observe(self, version, cells):
        """Met à jour les bornes basses avec une lecture (``cells`` : ``(objet, quantité)``, ``None``, ``False``...).
        Une case plus grande que le maximum prouvé, ou que la valeur de ``QUALIFIED``, contredit cette valeur :
        elle est oubliée (``forget``)."""
        seen = {}
        for cell in cells:
            cell = _cell(cell)
            if cell is not None and cell[1] > seen.get(cell[0], 0):
                seen[cell[0]] = cell[1]
        for item, count in seen.items():
            known = self.limit(item, version)
            if known is not None and count > known:
                self.forget(item, version)
            if count > self._lower.get((version, item), 0):
                self._lower[(version, item)] = count
        return seen

    def observe_change(self, version, before, after, *, vacated=()):
        """Preuve d'un maximum par **débordement**. ``before`` et ``after`` : le même ensemble de cases du joueur
        (``(objet, quantité)``, ``None``) lues exactement avant et après une action dont des objets ``X`` sont entrés
        dans l'inventaire (fabrication, récupération). ``vacated`` : objets que l'action a pu retirer de leur case
        (ingrédients consommés), dont une case peut ensuite recevoir ``X``. Rend ``{objet: maximum}`` des maximums
        prouvés.

        Règle du jeu : un objet ajouté remplit d'abord les piles existantes de même objet et n'ouvre une nouvelle case
        qu'une fois les autres pleines. Un maximum ``M`` d'un objet ``X`` est donc prouvé quand, après l'action :

        - aucune case n'est illisible ou non identifiée (avant et après) : une case cachée pourrait porter ``X`` ;
        - aucune case de ``X`` n'a diminué ni changé d'objet, et chaque case d'``X`` apparue (vide avant, ou case d'un
          objet de ``vacated``) est lue ;
        - au moins une case d'``X`` est **apparue**, et ``X`` occupe au moins **deux** cases ;
        - au plus **une** case d'``X`` a moins que le plus grand compte ``M`` ; elle est apparue (c'est la dernière
          remplie), et toutes les autres, existantes ou apparues, valent exactement ``M`` : elles sont pleines.

        Une case existante inchangée plus petite que ``M`` n'est pas prouvée stackable avec les nouvelles (autre
        variante du même objet) : aucune preuve. Une preuve qui contredit une valeur déjà connue (un maximum prouvé
        autre, une borne basse supérieure, une valeur de ``QUALIFIED`` autre) oublie cette valeur au lieu de la
        remplacer. Sans preuve, rien n'est conclu."""
        before, after = tuple(before), tuple(after)
        if len(before) != len(after) or any(c is False or (c is not None and _cell(c) is None)
                                            for c in before + after):
            return {}
        self.observe(version, after)
        proofs = {}
        for item in sorted({c[0] for c in after if c is not None}):
            maximum = self._overflow_maximum(item, before, after, frozenset(vacated))
            if maximum is None:
                continue
            known = self.limit(item, version)
            if (known is not None and known != maximum) or self.lower(item, version) > maximum:
                self.forget(item, version)  # contradiction : prudence, rien n'est conclu
                continue
            self._proven[(version, item)] = maximum
            proofs[item] = maximum
        return proofs

    @staticmethod
    def _overflow_maximum(item, before, after, vacated):
        counts, appeared = [], []
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            if old is not None and old[0] == item and (new is None or new[0] != item or new[1] < old[1]):
                return None
            if new is not None and new[0] == item:
                counts.append((new[1], index))
                if old is None or old[0] != item:
                    if old is not None and old[0] not in vacated:
                        return None
                    appeared.append(index)
        if not appeared or len(counts) < 2:
            return None
        maximum = max(count for count, _ in counts)
        short = [index for count, index in counts if count < maximum]
        if len(short) > 1 or (short and short[0] not in appeared):
            return None
        return maximum


def known_limit(stacks, item, version):
    """Maximum utilisable de ``item`` : prouvé ou qualifié (``stacks`` : ``StackKnowledge`` ou ``None``)."""
    return stack_limit(item, version) if stacks is None else stacks.limit(item, version)
