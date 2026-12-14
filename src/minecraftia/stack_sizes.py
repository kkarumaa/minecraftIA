"""Taille maximale de pile des objets vanilla, par version du jeu (lot E6.5).

La valeur vit dans le code du jeu, pas dans ses données : elle ne se lit donc pas depuis une instance. Cette table est
écrite à la main, relue, et versionnée ici. Règles d'usage (décision du joueur, 2026-12-14) :

- un objet absent de la table, ou une version non couverte, n'est **pas couvert** : aucune valeur par défaut implicite ;
- le 64 n'est pas un défaut : il vaut pour les seuls identifiants de ``_STACK_64``, liste fermée ;
- une valeur n'est **utilisée** qu'après qualification en jeu : elle doit figurer aussi dans ``QUALIFIED``. Sinon
  ``stack_limit`` rend ``None`` et le moteur applique sa règle actuelle (plus grande pile vue, voir
  ``screen_actions._predict_transfer``).

Qualifier une valeur : voir la procédure dans ``docs/execution-ecran.md`` (section 10.51) ; ajouter l'entrée à
``QUALIFIED`` avec un commentaire de provenance (version, échelle, date, preuve).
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
