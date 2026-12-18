"""Formes de sélection (contours) de blocs vanilla à forme partielle (QP2b de ``docs/monde-poser.md``, simulation).

Module pur : aucune entrée, aucune capture. La pose (``block_place``) calcule la face touchée par le rayon du regard
contre les **boîtes de sélection** du bloc d'appui (la forme « outline » que le jeu utilise pour le bloc visé et pour
l'utilisation : ``ClipContext.Block.OUTLINE``), pas contre le cube unité, quand l'appui a une forme partielle connue.

Une forme est une suite de boîtes ``(x0, y0, z0, x1, y1, z1)`` en blocs (seizièmes divisés par 16), relatives à
l'origine de la case. Les valeurs sont **écrites à la main** d'après le code vanilla de Minecraft 1.20.6 (méthode
``getShape`` des classes citées) ; elles restent **à qualifier en jeu** (``docs/monde-poser.md``, mesures à faire).

Règle de prudence : une forme n'est rendue que si la famille est couverte **et** que toutes les propriétés d'état dont
la famille a besoin sont lues, avec exactement l'ensemble de noms attendu (une ligne de propriété manquante ou en trop
signale une lecture incomplète) et des valeurs admises. Sinon ``outline`` rend ``None`` : forme inconnue, la pose est
refusée (``support_shape_unknown``) sans aucune entrée. Même une famille dont la forme ne dépend d'aucune propriété
(table d'enchantement, tailleur de pierre) exige l'état lu et complet (``{}`` pour la table d'enchantement, prouvé par
la ligne de tag qui suit l'identifiant) : la lecture complète des propriétés est la preuve que la bonne ligne a été lue.

Familles couvertes (identifiants ``minecraft:*`` seulement ; un bloc de mod n'est jamais couvert) : portes, trappes,
portillons, boutons, levier, enclumes, table d'enchantement, tailleur de pierre, lits. Toutes sont **interactives** (un
clic droit agit sur elles) : elles ne servent d'appui qu'accroupi ; les portes et trappes en fer, qui ne s'ouvrent pas
à la main, sont traitées de même (s'accroupir est sans effet de bord et évite une liste d'exceptions).
"""

CUBE = ((0.0, 0.0, 0.0, 1.0, 1.0, 1.0),)
HORIZONTAL = ("north", "south", "west", "east")
BOOLEAN = ("true", "false")


def box(x0, y0, z0, x1, y1, z1):
    """Boîte en seizièmes de bloc (comme ``Block.box`` du jeu) -> boîte en blocs."""
    return (x0 / 16, y0 / 16, z0 / 16, x1 / 16, y1 / 16, z1 / 16)


# --------------------------------------------------------------------------------------------------------------------
# Formes vanilla 1.20.6 (source : getShape des classes nommées, valeurs Block.box en seizièmes)
# --------------------------------------------------------------------------------------------------------------------

# DoorBlock : épaisseur 3/16. Les constantes portent le nom de la direction de la porte fermée qui les utilise.
DOOR_SOUTH, DOOR_NORTH = box(0, 0, 0, 16, 16, 3), box(0, 0, 13, 16, 16, 16)
DOOR_WEST, DOOR_EAST = box(13, 0, 0, 16, 16, 16), box(0, 0, 0, 3, 16, 16)
# getShape : fermée -> forme de sa direction ; ouverte -> charnière à droite / à gauche (la moitié haute et la moitié
# basse ont la même forme).
_DOOR = {"east": (DOOR_EAST, DOOR_NORTH, DOOR_SOUTH), "south": (DOOR_SOUTH, DOOR_EAST, DOOR_WEST),
         "west": (DOOR_WEST, DOOR_SOUTH, DOOR_NORTH), "north": (DOOR_NORTH, DOOR_WEST, DOOR_EAST)}

# TrapDoorBlock : fermée, 3/16 en bas ou en haut selon ``half`` ; ouverte, verticale contre le côté que donne
# ``facing``.
TRAPDOOR_BOTTOM, TRAPDOOR_TOP = box(0, 0, 0, 16, 3, 16), box(0, 13, 0, 16, 16, 16)
_TRAPDOOR_OPEN = {"north": box(0, 0, 13, 16, 16, 16), "south": box(0, 0, 0, 16, 16, 3),
                  "west": box(13, 0, 0, 16, 16, 16), "east": box(0, 0, 0, 3, 16, 16)}

# FenceGateBlock : la forme de sélection ne dépend pas de ``open`` (seule la collision change) ; 13/16 de haut dans un
# mur (``in_wall``) ; axe de ``facing``.
_GATE = {("x", False): box(6, 0, 0, 10, 16, 16), ("z", False): box(0, 0, 6, 16, 16, 10),
         ("x", True): box(6, 0, 0, 10, 13, 16), ("z", True): box(0, 0, 6, 16, 13, 10)}

# ButtonBlock : 6 x 4 px, épais de 2 px (1 px enfoncé, ``powered``) ; ``face`` sol/mur/plafond, ``facing``.
_BUTTON_WALL = {False: {"north": box(5, 6, 14, 11, 10, 16), "south": box(5, 6, 0, 11, 10, 2),
                        "west": box(14, 6, 5, 16, 10, 11), "east": box(0, 6, 5, 2, 10, 11)},
                True: {"north": box(5, 6, 15, 11, 10, 16), "south": box(5, 6, 0, 11, 10, 1),
                       "west": box(15, 6, 5, 16, 10, 11), "east": box(0, 6, 5, 1, 10, 11)}}
_BUTTON_FLAT = {("floor", "x", False): box(6, 0, 5, 10, 2, 11), ("floor", "z", False): box(5, 0, 6, 11, 2, 10),
                ("floor", "x", True): box(6, 0, 5, 10, 1, 11), ("floor", "z", True): box(5, 0, 6, 11, 1, 10),
                ("ceiling", "x", False): box(6, 14, 5, 10, 16, 11), ("ceiling", "z", False): box(5, 14, 6, 11, 16, 10),
                ("ceiling", "x", True): box(6, 15, 5, 10, 16, 11), ("ceiling", "z", True): box(5, 15, 6, 11, 16, 10)}

# LeverBlock : socle 6 x 8 px, saillie 6 px ; ``powered`` ne change pas la forme.
_LEVER_WALL = {"north": box(5, 4, 10, 11, 12, 16), "south": box(5, 4, 0, 11, 12, 6),
               "west": box(10, 4, 5, 16, 12, 11), "east": box(0, 4, 5, 6, 12, 11)}
_LEVER_FLAT = {("floor", "z"): box(5, 0, 4, 11, 6, 12), ("floor", "x"): box(4, 0, 5, 12, 6, 11),
               ("ceiling", "z"): box(5, 10, 4, 11, 16, 12), ("ceiling", "x"): box(4, 10, 5, 12, 16, 11)}

# AnvilBlock : forme composée exacte (socle, deux pieds, tablette), selon l'axe de ``facing``. Aucune réduction à
# l'enveloppe : la boîte touchée la plus proche est calculée sur les quatre boîtes.
_ANVIL_BASE = box(2, 0, 2, 14, 4, 14)
_ANVIL = {"x": (_ANVIL_BASE, box(3, 4, 4, 13, 5, 12), box(4, 5, 6, 12, 10, 10), box(0, 10, 3, 16, 16, 13)),
          "z": (_ANVIL_BASE, box(4, 4, 3, 12, 5, 13), box(6, 5, 4, 10, 10, 12), box(3, 10, 0, 13, 16, 16))}

# EnchantingTableBlock (12/16) et StonecutterBlock (9/16) : une seule boîte, sans propriété utile.
ENCHANTING_TABLE = (box(0, 0, 0, 16, 12, 16),)
STONECUTTER = (box(0, 0, 0, 16, 9, 16),)

# BedBlock : planche 3..9/16 et deux pieds 3 x 3 x 3 du côté opposé à la direction de l'autre moitié du lit
# (getConnectedDirection(state).getOpposite()). Les pieds sont sous la planche : ils ne masquent ni sa face du haut ni
# ses faces extérieures, mais ils sont gardés pour que la boîte la plus proche reste exacte sous la planche.
_BED_BASE = box(0, 3, 0, 16, 9, 16)
_BED_LEGS = {"north": (box(0, 0, 0, 3, 3, 3), box(13, 0, 0, 16, 3, 3)),
             "south": (box(0, 0, 13, 3, 3, 16), box(13, 0, 13, 16, 3, 16)),
             "west": (box(0, 0, 0, 3, 3, 3), box(0, 0, 13, 3, 3, 16)),
             "east": (box(13, 0, 0, 16, 3, 3), box(13, 0, 13, 16, 3, 16))}
_OPPOSITE = {"north": "south", "south": "north", "west": "east", "east": "west"}

# Noms des propriétés d'état de chaque famille en 1.20.6 (ensemble exact, tel que F3 les liste).
PROPERTIES = {
    "door": frozenset({"facing", "half", "hinge", "open", "powered"}),
    "trapdoor": frozenset({"facing", "half", "open", "powered", "waterlogged"}),
    "fence_gate": frozenset({"facing", "in_wall", "open", "powered"}),
    "button": frozenset({"face", "facing", "powered"}),
    "lever": frozenset({"face", "facing", "powered"}),
    "anvil": frozenset({"facing"}),
    "enchanting_table": frozenset(),
    "stonecutter": frozenset({"facing"}),
    "bed": frozenset({"facing", "occupied", "part"}),
}
# Valeurs admises (toute autre valeur : forme inconnue).
VALUES = {"facing": HORIZONTAL, "half": ("upper", "lower", "top", "bottom"), "hinge": ("left", "right"),
          "open": BOOLEAN, "powered": BOOLEAN, "waterlogged": BOOLEAN, "in_wall": BOOLEAN, "occupied": BOOLEAN,
          "face": ("floor", "wall", "ceiling"), "part": ("head", "foot")}
_HALF = {"door": ("upper", "lower"), "trapdoor": ("top", "bottom")}


def family(block_id):
    """Famille couverte de ``block_id`` (``"door"``, ``"trapdoor"``…), ou ``None`` (bloc plein, autre forme, bloc de
    mod)."""
    if not isinstance(block_id, str) or not block_id.startswith("minecraft:"):
        return None
    path = block_id.split(":", 1)[1]
    if path in ("anvil", "chipped_anvil", "damaged_anvil"):
        return "anvil"
    if path in ("lever", "enchanting_table", "stonecutter"):
        return path
    for suffix, name in (("_trapdoor", "trapdoor"), ("_fence_gate", "fence_gate"), ("_door", "door"),
                         ("_button", "button"), ("_bed", "bed")):
        if path.endswith(suffix):
            return name
    return None


def _axis(facing):
    return "x" if facing in ("west", "east") else "z"


def _valid_state(name, state):
    if not isinstance(state, dict) or set(state) != PROPERTIES[name]:
        return False
    if any(value not in VALUES[key] for key, value in state.items()):
        return False
    return name not in _HALF or state["half"] in _HALF[name]


def outline(block_id, state=None):
    """Boîtes de sélection de ``block_id`` dans l'état ``state`` (dictionnaire ``nom -> valeur`` lu dans F3), ou
    ``None`` si la forme n'est pas connue avec certitude (famille non couverte, état absent, incomplet ou inattendu).
    Un bloc hors des familles couvertes rend ``None`` : l'appelant garde alors son propre traitement (cube unité pour
    un bloc plein)."""
    name = family(block_id)
    if name is None:
        return None
    if not _valid_state(name, state):
        return None
    facing = state.get("facing")
    if name == "door":
        closed, right, left = _DOOR[facing]
        return ((closed if state["open"] == "false" else right if state["hinge"] == "right" else left),)
    if name == "trapdoor":
        if state["open"] == "false":
            return (TRAPDOOR_TOP if state["half"] == "top" else TRAPDOOR_BOTTOM,)
        return (_TRAPDOOR_OPEN[facing],)
    if name == "fence_gate":
        return (_GATE[(_axis(facing), state["in_wall"] == "true")],)
    if name == "button":
        pressed = state["powered"] == "true"
        if state["face"] == "wall":
            return (_BUTTON_WALL[pressed][facing],)
        return (_BUTTON_FLAT[(state["face"], _axis(facing), pressed)],)
    if name == "lever":
        if state["face"] == "wall":
            return (_LEVER_WALL[facing],)
        return (_LEVER_FLAT[(state["face"], _axis(facing))],)
    if name == "anvil":
        return _ANVIL[_axis(facing)]
    if name == "enchanting_table":
        return ENCHANTING_TABLE
    if name == "stonecutter":
        return STONECUTTER
    # lit : direction de l'autre moitié (tête : opposée à ``facing`` ; pied : ``facing``), pieds du côté opposé
    connected = _OPPOSITE[facing] if state["part"] == "head" else facing
    return (_BED_BASE,) + _BED_LEGS[_OPPOSITE[connected]]


def interactive(block_id):
    """Vrai pour un bloc d'une famille couverte : un clic droit agit sur lui, il ne sert d'appui qu'accroupi."""
    return family(block_id) is not None


__all__ = ["BOOLEAN", "CUBE", "ENCHANTING_TABLE", "PROPERTIES", "STONECUTTER", "VALUES", "box", "family",
           "interactive", "outline"]
