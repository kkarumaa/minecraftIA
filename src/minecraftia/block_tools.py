"""Outil adapté à un bloc, d'après les tags de blocs et d'objets des jars du client et des mods (chantier « agir sur le
monde », lot A). Module pur : aucune entrée-sortie ; la lecture des jars est dans ``runtime/tag_files.py``.

Rien n'est codé en table : les familles viennent des tags ``<ns>:mineable/<famille>``, les paliers de
``needs_<palier>_tool`` et (1.20.5+) de ``incorrect_for_<palier>_tool``. Ce que les données ne disent pas reste
inconnu (``None``) : ainsi la pierre en vanilla est mineable à la pioche sans palier lu, alors que le jeu ne la donne
qu'avec une pioche (règle du code du jeu, pas des données).
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

TIERS = ("wooden", "stone", "iron", "diamond", "netherite")  # ordre vanilla ; « golden » vaut « wooden »
TOOL_KINDS = ("pickaxe", "axe", "shovel", "hoe", "sword")
MAX_TAG_BYTES = 1 << 20  # un tag réel fait quelques Ko
MAX_TAG_DEPTH = 32  # profondeur maximale des références ``#ns:tag``
MAX_TAG_VISITS = 10_000  # tags visités au plus pour résoudre un tag (borne de coût)

MEMBER = re.compile(r"data/([a-z0-9_.\-]+)/tags/(blocks?|items?)/([a-z0-9_./\-]+)\.json")
RESOURCE_ID = re.compile(r"[a-z0-9_.\-]+:[a-z0-9_./\-]+")
CONDITION_KEYS = ("conditions", "forge:conditions", "fabric:load_conditions", "neoforge:conditions")
_TIER_ALIASES = {"golden": "wooden", "gold": "wooden", "wood": "wooden"}
_KIND_TAGS = {"pickaxes": "pickaxe", "axes": "axe", "shovels": "shovel", "hoes": "hoe", "swords": "sword"}
_MINEABLE = re.compile(r"[^:]+:mineable/([a-z0-9_.\-/]+)")
_TIER_TAG = re.compile(r"[^:]+:(needs|incorrect_for)_([a-z]+)_tool")
_VANILLA_TOOL = re.compile(r"minecraft:([a-z]+)_(" + "|".join(TOOL_KINDS) + ")")


@dataclass(frozen=True)
class BlockTags:
    blocks: Mapping[str, frozenset[str]]  # tag de bloc « ns:chemin » -> identifiants de blocs (tags imbriqués résolus)
    items: Mapping[str, frozenset[str]]  # tag d'objet « ns:chemin » -> identifiants d'objets (résolus)
    sources: tuple[str, ...] = ()  # jars lus (noms de fichiers seulement)


@dataclass(frozen=True)
class ToolRequirement:
    block: str  # « minecraft:stone »
    known: bool  # le bloc apparaît dans au moins un tag lu (sinon tout est inconnu)
    tool_kinds: tuple[str, ...]  # familles qui accélèrent : « pickaxe », « axe », « shovel », « hoe », « sword »…
    min_tier: str | None  # palier minimal exigé (needs_*_tool / incorrect_for_*_tool), None = aucun lu
    requires_tool: bool | None  # True : sans outil adapté, rien n'est obtenu ; False : prouvé non requis ;
    # None : non dit par les données (cas général d'un bloc mineable sans palier)
    evidence: tuple[str, ...] = ()  # tags qui fondent la réponse


# ---------------------------------------------------------------------------------------------------------------
# Analyse des documents de tags (pure)


def _identifier(value):
    """Identifiant ``espace:chemin`` (``minecraft:`` par défaut) ou ``None`` s'il est invalide."""
    if not isinstance(value, str):
        return None
    if ":" not in value:
        value = "minecraft:" + value
    return value if RESOURCE_ID.fullmatch(value) else None


def parse_tag_document(document):
    """``(valeurs, remplace)`` : ``valeurs`` = identifiants (``ns:objet``) et références (``#ns:tag``). Une entrée
    ``{"id": ..., "required": false}`` est lue comme l'identifiant seul (absente, elle ne résout rien). Lève
    ``ValueError`` (document invalide ou conditionnel) ; une entrée invalide est ignorée."""
    if not isinstance(document, dict) or not isinstance(document.get("values"), list):
        raise ValueError("invalid")
    if any(key in document for key in CONDITION_KEYS):
        raise ValueError("conditions")
    values = []
    for value in document["values"]:
        if isinstance(value, dict):
            value = value.get("id")
        if not isinstance(value, str):
            continue
        if value.startswith("#"):
            identifier = _identifier(value[1:])
            if identifier is not None:
                values.append("#" + identifier)
        else:
            identifier = _identifier(value)
            if identifier is not None:
                values.append(identifier)
    replace = document.get("replace", False)
    if replace in ("true", "false"):  # lu ainsi par le jeu (Gson)
        replace = replace == "true"
    if type(replace) is not bool:
        raise ValueError("invalid")
    return tuple(values), replace


def classify_tag_member(name):
    """``('block' | 'item', 'ns:chemin')`` d'un nom d'entrée d'archive, ou ``None`` si ce n'est pas un tag de bloc
    ou d'objet. Les dossiers ``blocks``/``items`` (≤ 1.20.6) et ``block``/``item`` (1.21+) sont équivalents."""
    found = MEMBER.fullmatch(name) if isinstance(name, str) else None
    if found is None or ".." in found.group(3):
        return None
    return ("block" if found.group(2).startswith("block") else "item"), f"{found.group(1)}:{found.group(3)}"


@dataclass
class TagCollector:
    """Accumule les documents de tags dans l'ordre de lecture (client, puis mods) : les valeurs s'ajoutent,
    ``replace: true`` remplace ce qui précède. ``skipped`` compte les documents ignorés par motif."""

    raw: dict = field(default_factory=lambda: {"block": {}, "item": {}})
    skipped: dict = field(default_factory=dict)

    def add_member(self, name, data):
        """Ajoute un document ; renvoie ``True`` s'il est retenu. Un nom étranger est ignoré sans être compté."""
        classified = classify_tag_member(name)
        if classified is None:
            return False
        kind, identifier = classified
        try:
            if len(data) > MAX_TAG_BYTES:
                raise ValueError("too_large")
            document = json.loads(bytes(data).decode("utf-8-sig"))
            values, replace = parse_tag_document(document)
        except (ValueError, RecursionError) as error:  # JSON, UTF-8 et document invalides
            reason = str(error) if str(error) in ("conditions", "too_large") else "invalid"
            self.skipped[reason] = self.skipped.get(reason, 0) + 1
            return False
        known = [] if replace else list(self.raw[kind].get(identifier, ()))
        known.extend(value for value in values if value not in known)
        self.raw[kind][identifier] = known
        return True

    def build(self, sources=()):
        return BlockTags(_resolve_all(self.raw["block"]), _resolve_all(self.raw["item"]), tuple(sources))


def _resolve_tag(root, raw):
    """Identifiants de ``root`` avec références résolues. Un cycle, une profondeur ou un nombre de visites au-delà
    des bornes n'ajoutent rien (jamais d'exception)."""
    result, visited = set(), 0
    stack = [(root, 0, (root,))]
    while stack:
        tag, depth, path = stack.pop()
        visited += 1
        if visited > MAX_TAG_VISITS:
            break
        for value in raw.get(tag, ()):
            if not value.startswith("#"):
                result.add(value)
                continue
            target = value[1:]
            if target in path or depth + 1 > MAX_TAG_DEPTH or target not in raw:
                continue
            stack.append((target, depth + 1, path + (target,)))
    return frozenset(result)


def _resolve_all(raw):
    return {tag: _resolve_tag(tag, raw) for tag in raw}


def parse_tags(files, sources=()):
    """``BlockTags`` des documents ``files`` (nom d'entrée d'archive -> octets), lus dans l'ordre du mapping."""
    collector = TagCollector()
    for name, data in files.items():
        collector.add_member(name, data)
    return collector.build(sources)


# ---------------------------------------------------------------------------------------------------------------
# Outils et exigences


def _tier_name(raw):
    raw = _TIER_ALIASES.get(raw, raw)
    return raw if raw in TIERS else None


def tool_for_block(block, tags):
    """Famille(s) d'outil et palier d'un bloc d'après ``tags`` ; voir ``ToolRequirement``. Le palier tiré de
    ``incorrect_for_*`` n'est retenu que si le bloc figure dans l'un de ces tags : un bloc absent de tous (la pierre,
    la terre) n'a pas de palier lu, ``requires_tool`` reste donc ``None`` (ou ``False`` si aucun tag de mineur)."""
    known = any(block in members for members in tags.blocks.values())
    kinds, evidence = set(), []
    needs, incorrect_members, incorrect_present = {}, set(), {}
    for tag, members in tags.blocks.items():
        mineable = _MINEABLE.fullmatch(tag)
        listed = block in members
        if mineable is not None:
            if listed:
                kinds.add(mineable.group(1))
                evidence.append(f"#{tag}")
            continue
        found = _TIER_TAG.fullmatch(tag)
        tier = _tier_name(found.group(2)) if found is not None else None
        if tier is None:
            continue
        if found.group(1) == "needs":
            if listed:
                needs.setdefault(tier, []).append(tag)
        else:
            incorrect_present.setdefault(tier, False)
            if listed:
                incorrect_present[tier] = True
                incorrect_members.add(tier)
                evidence.append(f"#{tag}")
    needs_tier = max(needs, key=TIERS.index) if needs else None
    for tier in sorted(needs, key=TIERS.index):
        evidence.extend(f"#{tag}" for tag in needs[tier])
    incorrect_tier = None
    if incorrect_members:
        for tier in TIERS:
            if tier in incorrect_present and not incorrect_present[tier]:
                incorrect_tier = tier
                break
    min_tier = max((t for t in (needs_tier, incorrect_tier) if t is not None), key=TIERS.index, default=None)
    if needs_tier is not None and incorrect_tier is not None and needs_tier != incorrect_tier:
        evidence.append(f"tier_conflict:needs={needs_tier},incorrect_for={incorrect_tier}")
    if min_tier is not None:
        requires = True
    elif known and not kinds and not incorrect_members:
        requires = False
    else:
        requires = None
    return ToolRequirement(block, known, tuple(sorted(kinds)), min_tier, requires, tuple(evidence))


def _kind_from_tags(item, tags):
    kinds = set()
    for tag, members in tags.items.items():
        if item not in members:
            continue
        name = tag.split(":", 1)[1]
        if name.startswith("tools/"):
            name = name[len("tools/"):]
        kind = _KIND_TAGS.get(name)
        if kind is not None:
            kinds.add(kind)
    return min(kinds) if kinds else None


def tool_kind(item, tags):
    """Famille d'un objet outil : tags d'objets (``pickaxes``, ``axes``, ``shovels``, ``hoes``, ``swords``, aussi sous
    ``tools/``) ; à défaut, et pour ``minecraft:`` seulement, l'identifiant ``minecraft:<palier>_<famille>`` (palier
    de ``TIERS`` ou ``golden``). ``None`` : non outil ou inconnu (un objet de mod sans tag reste inconnu)."""
    if not isinstance(item, str):
        return None
    found = _kind_from_tags(item, tags)
    if found is not None:
        return found
    parsed = _VANILLA_TOOL.fullmatch(item)
    if parsed is not None and _tier_name(parsed.group(1)) is not None:
        return parsed.group(2)
    return None


def tool_tier(item, tags):
    """Palier d'un outil vanilla déduit de ``minecraft:<palier>_<famille>`` (``golden`` vaut ``wooden``) ; ``None`` si
    inconnu : un outil de mod n'a pas de palier lisible dans les tags (tous les paliers y partagent le tag de
    famille), il n'est jamais inventé. ``tags`` est gardé pour l'interface et les évolutions."""
    del tags
    parsed = _VANILLA_TOOL.fullmatch(item) if isinstance(item, str) else None
    return _tier_name(parsed.group(1)) if parsed is not None else None


def drops_with(requirement, item, tags):
    """L'objet du bloc est-il obtenu en cassant avec ``item`` (``None`` = main vide) ? ``None`` = inconnu.

    Main vide, non-outil ou outil d'une autre famille : ``False`` si ``requires_tool`` est vrai, ``True`` s'il est faux,
    ``None`` sinon. Outil de la bonne famille : palier connu ≥ ``min_tier`` donne ``True``, inférieur ``False`` ;
    palier inconnu avec ``min_tier`` donne ``None`` ; sans ``min_tier`` (donc ``requires_tool`` ``None`` ou ``False``)
    la bonne famille suffit : en vanilla un bloc mineable sans palier (pierre) donne son objet avec tout outil de la
    famille, y compris en bois."""
    kind = tool_kind(item, tags) if item is not None else None
    if kind is None or kind not in requirement.tool_kinds:
        if requirement.requires_tool is None:
            return None
        return not requirement.requires_tool
    if requirement.min_tier is None:
        return True
    tier = tool_tier(item, tags)
    if tier is None:
        return None
    return TIERS.index(tier) >= TIERS.index(requirement.min_tier)


UNBREAKABLE_TAG = "minecraft:wither_immune"  # bedrock, barrière, blocs de commande, portails, structure… : incassables


def unbreakable(block, tags):
    """Le bloc est-il incassable en survie d'après les tags lus ? ``True`` : il figure dans ``#minecraft:wither_immune``
    (bedrock, barrière, blocs de commande, cadre et portails du Bout, bloc de structure…) ; ``False`` : le tag est lu et
    ne le liste pas ; ``None`` : le tag n'est pas dans les données (jamais deviné). Sert à ne jamais prendre un bloc
    incassable pour cassable à main vide : ``requires_tool`` est faux pour la bedrock (aucun tag d'outil), ce qui ne
    veut pas dire qu'on peut la casser."""
    members = tags.blocks.get(UNBREAKABLE_TAG)
    if members is None:
        return None
    return block in members


def empty_hand_drops(requirement, tags):
    """Main vide **sans perte** : le bloc donne son objet à main nue d'après les données (``drops_with`` vrai) et n'est
    pas incassable (``unbreakable`` faux, donc lu). Inconnu ou incassable : ``False`` (refus par défaut)."""
    return drops_with(requirement, None, tags) is True and unbreakable(requirement.block, tags) is False


def rank_tools(requirement, items, tags):
    """Parmi ``items``, ceux de la bonne famille dont ``drops_with`` n'est pas ``False``, le meilleur d'abord : palier
    connu du plus haut au plus bas, puis palier inconnu ; ordre stable ; vide sans famille connue pour le bloc."""
    if not requirement.tool_kinds:
        return ()
    kept, seen = [], set()
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        kind = tool_kind(item, tags)
        if kind is None or kind not in requirement.tool_kinds or drops_with(requirement, item, tags) is False:
            continue
        tier = tool_tier(item, tags)
        kept.append((item, TIERS.index(tier) if tier is not None else None))
    known = sorted((entry for entry in kept if entry[1] is not None), key=lambda entry: -entry[1])
    unknown = [entry for entry in kept if entry[1] is None]
    return tuple(item for item, _ in known + unknown)


__all__ = ["TIERS", "BlockTags", "ToolRequirement", "TagCollector", "parse_tags", "parse_tag_document",
           "classify_tag_member", "tool_for_block", "tool_kind", "tool_tier", "drops_with", "empty_hand_drops",
           "rank_tools", "unbreakable"]
