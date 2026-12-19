"""Contrat d'observation par écran (lot 0, section 1 de docs/observation-ecran.md).

Chaque valeur porte sa source et sa qualité. Une valeur non validée devient inconnue (``value=None``) :
``to_engine`` la transmet comme inconnue si elle est facultative.
"""

import math
import re
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from typing import TYPE_CHECKING

from .engine import ITEM, MAX_AGE, Observation, Unidentified, UnidentifiedStack
from .screen_contracts import WindowIdentity
from .state import Reading, Uncertain, vector

if TYPE_CHECKING:
    from .hotbar import HotbarReading
    from .screen_vitals import VitalsReading

DIMENSION = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
DAY_LENGTH = 24000
CARRIED_FIELDS = ("interface", "dimension", "stationary", "empty_hands")  # repris par une lecture composée
TICKS_PER_SECOND = 20
MAX_PHASE_FRAME_GAP = 1.0  # s, hypothèse de continuité à qualifier
DAY_END = 12000
SLEEP_START = 12542  # seuil indicatif par temps clair
SLEEP_END = 22500   # arrêt prudent avant l'aurore
PLAYER_SLOTS = 36
CHEST_SIZES = (27, 54)


class Source(Enum):
    SCREEN = "screen"  # lu directement à l'écran
    DERIVED = "derived"  # calculé : écart entre deux lectures, recoupement, continuité d'interface
    CONFIG = "config"  # options.txt (lecture seule) ou configuration de session
    OPERATOR = "operator"  # saisi par le joueur (mode assisté)
    UNKNOWN = "unknown"


class Quality(Enum):
    OK = "ok"
    UNREADABLE = "unreadable"  # pixels présents, lecture non validée
    MASKED = "masked"  # information absente de l'écran
    STALE = "stale"  # trop ancienne, ou trame antérieure à la barrière demandée
    INCONSISTENT = "inconsistent"  # recoupement ou continuité en échec


# Gravité décroissante : le code de ScreenUncertain est celui du pire champ.
SEVERITY = (Quality.INCONSISTENT, Quality.STALE, Quality.UNREADABLE, Quality.MASKED)
BLOCKING_PROBLEMS = frozenset({"inconsistent", "stale"})


class Interface(Enum):
    WORLD = "world"
    INVENTORY = "inventory"
    CHEST = "chest"
    FURNACE = "furnace"
    CRAFTING = "crafting"
    BED = "bed"
    PAUSE = "pause"
    CHAT = "chat"
    OTHER_SCREEN = "other_screen"
    UNKNOWN = "unknown"


UNDER_MENU_UNKNOWN = frozenset({Interface.BED, Interface.CRAFTING, Interface.FURNACE})  # F3 masqué : inconnu
SCREEN_NAME = {Interface.WORLD: "jeu", Interface.CHEST: "coffre", Interface.BED: "lit"}
OTHER_SCREENS = frozenset({Interface.INVENTORY, Interface.FURNACE, Interface.CRAFTING, Interface.PAUSE,
                           Interface.CHAT, Interface.OTHER_SCREEN})
# Écrans sans menu lu (pause, mort, chat) : aucune action n'y a lieu ; refus explicite ``unsupported_interface``.
UNSUPPORTED_SCREENS = frozenset({Interface.PAUSE, Interface.CHAT, Interface.OTHER_SCREEN})

# Clés de Observation.metadata produites par to_engine. Les clés lues par engine.same_evidence et
# verify_observed y figurent ; ``provenance`` est l'ajout additif de la section 2.3 (ignoré du moteur).
METADATA_KEYS = ("window", "focused", "hwnd", "pid", "integrated", "menu_id", "menu_revision",
                 "menu_slot_centers", "target_chest_partner", "open_chest_partner", "provenance")


class ScreenUncertain(Uncertain):
    """Observation par écran inexploitable ; ``code`` ∈ {unreadable, masked, stale, inconsistent,
    unsupported_interface}."""

    def __init__(self, code, message, names=()):
        super().__init__(message)
        self.code = code
        self.names = tuple(names)


@dataclass(frozen=True)
class Field[T]:
    value: T | None  # None dès que quality != OK
    quality: Quality
    source: Source
    confidence: float  # 0..1 ; 1.0 réservé à une correspondance exacte validée par recoupement
    captured_at: float | None  # time.monotonic() de la trame d'origine (None pour CONFIG)
    evidence: str = ""  # règle et région utilisées, pour le journal (jamais de coordonnées réelles)
    # Ajout additif (lot ID3, I6 option B) : objets dont le gabarit (S1) correspond à la case, **ensemble complet** ;
    # ``None`` = S1 sans avis (illisible, non appliquée). ``()`` = S1 a lu la case et aucun gabarit ne correspond.
    # Une pile inconnue peut toujours être un objet sans gabarit ; seul un objet dont le gabarit est confirmé par
    # ailleurs et absent de l'ensemble est écarté (``engine.anonymous_blockers``). Hors comparaison et hors ``repr`` :
    # ne change ni l'égalité ni l'affichage des champs existants.
    candidates: tuple[str, ...] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        if self.candidates is not None and (not isinstance(self.candidates, tuple)
                                            or not all(isinstance(c, str) for c in self.candidates)):
            raise Uncertain("Champ : candidats invalides.")
        if not isinstance(self.quality, Quality) or not isinstance(self.source, Source):
            raise Uncertain("Champ : qualité ou source invalide.")
        if (type(self.confidence) not in (int, float) or not math.isfinite(self.confidence)
                or not 0 <= self.confidence <= 1):
            raise Uncertain("Champ : confiance hors de 0..1.")
        if self.captured_at is not None and (
                type(self.captured_at) not in (int, float) or not math.isfinite(self.captured_at)):
            raise Uncertain("Champ : horodatage invalide.")
        if self.quality is not Quality.OK and self.value is not None:
            raise Uncertain("Champ : une valeur non validée doit rester inconnue.")
        if self.quality is Quality.OK and self.source is Source.UNKNOWN:
            raise Uncertain("Champ : une valeur validée exige une source.")

    @property
    def ok(self):
        return self.quality is Quality.OK

    @classmethod
    def valid(cls, value, source, confidence, captured_at, evidence="", candidates=None):
        return cls(value, Quality.OK, source, confidence, captured_at, evidence, candidates)

    @classmethod
    def unknown(cls, quality=Quality.UNREADABLE, captured_at=None, evidence="", source=Source.SCREEN,
                candidates=None):
        if quality is Quality.OK:
            raise Uncertain("Un champ inconnu ne peut pas avoir la qualité OK.")
        return cls(None, quality, source, 0.0, captured_at, evidence, candidates)


NOT_READ = Field.unknown(Quality.MASKED, evidence="non lu", source=Source.UNKNOWN)


@dataclass(frozen=True)
class Problem:
    code: str  # unreadable, masked, stale, inconsistent, ou motif de capacité (reduced_debug_info…)
    field: str
    detail: str = ""


@dataclass(frozen=True)
class SlotReading:
    index: int
    center: tuple[int, int]  # pixels client, pour le clic (E6)
    item: Field[str | None]  # "minecraft:..." ; None valide = case vide
    count: Field[int | None]  # None (ou 0) valide = case vide ; 1 pour une pile non annotée


@dataclass(frozen=True)
class MenuReading:
    kind: Field[Interface]
    title: Field[str | None]
    slots: tuple[SlotReading, ...]  # conteneur d'abord, puis 36 cases du joueur
    cursor_empty: Field[bool]
    progress: Field[float | None] = NOT_READ
    fingerprint: str = ""  # type + géométrie + échelle, stable tant que le même menu reste ouvert
    # Ajouts au document (nécessaires à to_engine, section 2.3) : identité du coffre ouvert, DERIVED.
    open_chest: Field[tuple[int, int, int] | None] = NOT_READ
    open_chest_partner: Field[tuple[int, int, int] | None] = NOT_READ
    # Four (E8.3) : flamme du combustible, 0 à 1 (rangées allumées de la forme), lue par masque de forme.
    flame: Field[float | None] = NOT_READ


@dataclass(frozen=True)
class WorldReading:
    position: Field[tuple[float, float, float]]
    yaw: Field[float]
    pitch: Field[float]
    dimension: Field[str]
    target_block: Field[tuple[int, int, int] | None]
    target_type: Field[str | None]
    stationary: Field[bool]
    empty_hands: Field[bool]
    phase: Field[str]  # "jour" | "nuit" ; inconnue = qualité non OK
    day_tick: Field[int | None] = NOT_READ  # DERIVED, jamais lu à l'écran
    target_chest_partner: Field[tuple[int, int, int] | None] = NOT_READ  # ajout au document (2.3)
    # Lecture de la barre rapide (lot B de docs/monde-barre-rapide.md) ; None hors vue de jeu. Interne : exclue de
    # ``jsonable`` et de ``to_engine`` tant que le protocole ne l'expose pas.
    hotbar: "HotbarReading | None" = None
    # Barres de survie (lot A de docs/monde-survie.md) ; None hors vue de jeu ou sans sprites. Interne : exclue de
    # ``jsonable`` ; ``to_engine`` n'en publie que la forme additive ``metadata["vitals"]``.
    vitals: "VitalsReading | None" = None


@dataclass(frozen=True)
class ScreenObservation:
    session_id: str
    seq: int  # devient Observation.tick
    captured_at: float  # trame la plus ancienne dont dépend un champ de sécurité
    window: WindowIdentity
    profile_fingerprint: str
    world: WorldReading
    menu: MenuReading | None
    problems: tuple[Problem, ...] = ()
    interface: Field[Interface] = NOT_READ  # ajout au document : interface ouverte, y compris la vue de jeu
    carried_since: float | None = None  # lecture composée (``ScreenControl._adopt``) : trame des champs repris

    def to_dict(self):
        return jsonable(self)

    def to_engine(self, *, now=None, max_age=MAX_AGE, thumbnails=None):
        """``Observation`` du moteur, ou ``ScreenUncertain`` ; ne devine aucune valeur.

        ``thumbnails`` (facultatif, ``{indice de case: vignette}`` de la même lecture) : active la distinction du lot
        ID3 (I6, option B) entre **pile non identifiée** (case occupée, quantité lue, vignette lue, objet inconnu) et
        **case non lue**. Une case non lue rend toujours son groupe inconnu (``None``). Une pile non identifiée le
        rend aussi dans ``chest_slots`` / ``player_slots`` (les champs publics ne changent pas de sens) ; le groupe
        reste lisible pour le moteur par le marqueur interne ``Observation.unidentified``. Sans ``thumbnails``, aucune
        pile n'est reconnue non identifiée : comportement antérieur."""
        if (not isinstance(self.session_id, str) or not self.session_id or type(self.seq) is not int
                or self.seq < 0 or not isinstance(self.profile_fingerprint, str)
                or type(self.captured_at) not in (int, float) or not math.isfinite(self.captured_at)):
            raise ScreenUncertain("unreadable", "Observation par écran : identité ou horodatage invalide.")
        blocking = [p for p in self.problems if p.code in BLOCKING_PROBLEMS]
        if blocking:
            first = blocking[0]
            message = f"Observation par écran inutilisable : {first.field} {first.detail}".strip()
            raise ScreenUncertain(first.code, message, [p.field for p in blocking])
        if self.window.minimized:
            raise ScreenUncertain("masked", "La fenêtre de jeu est réduite.", ["window"])
        if now is not None and now - self.captured_at > max_age:
            raise ScreenUncertain("stale", "Observation par écran périmée.", ["captured_at"])
        width, height = self.window.size
        if width <= 0 or height <= 0:
            raise ScreenUncertain("inconsistent", "Rectangle client invalide.", ["window"])

        if self.menu is None and self.interface.ok and self.interface.value in UNSUPPORTED_SCREENS:
            # Avant l'exigence des champs du monde : un écran de pause, de mort ou de chat n'a pas de menu lu et aucune
            # action n'y a lieu, quel que soit l'état de F3 ou de la barre rapide (code explicite pour la manageuse).
            raise ScreenUncertain("unsupported_interface",
                                  "Écran non pris en charge (pause, mort, chat…) : aucune action n'y a lieu.",
                                  ["interface"])
        world, menu = self.world, self.menu
        needed = {"interface": self.interface, "position": world.position, "yaw": world.yaw,
                  "pitch": world.pitch, "dimension": world.dimension, "target_block": world.target_block,
                  "target_type": world.target_type, "stationary": world.stationary}
        # Mains vides : exigées en vue de jeu, où ``open`` et ``sleep`` en dépendent. Sous un menu, aucune action ne les
        # lit (``close`` exige le curseur vide lu dans le menu, ``transfer_exact`` l'identité du coffre) : un champ
        # non établi (nouveau processus sans vue de jeu précédente, case choisie illisible) est transmis inconnu
        # (``None``) au lieu de refuser toute l'observation. Une valeur établie reste validée comme avant, et une
        # qualité ``stale`` ou ``inconsistent`` refuse toujours.
        hands_unknown = (menu is not None and not world.empty_hands.ok
                         and world.empty_hands.quality in (Quality.MASKED, Quality.UNREADABLE))
        if not hands_unknown:
            needed["empty_hands"] = world.empty_hands
        # Bloc visé et son type : sous un menu, aucune action ne les lit (``open``, ``sleep``, ``navigate`` et
        # ``target`` exigent la vue de jeu ; l'identité du coffre ouvert vient de la visée d'avant l'ouverture,
        # recoupée par le lecteur). Une ligne de F3 coupée par le panneau du menu (qualité ``masked``) est transmise
        # inconnue (``None``) ; une ligne illisible (hors du panneau), ``stale`` ou ``inconsistent`` refuse toujours.
        # En vue de jeu : inchangé.
        pair = (world.target_block, world.target_type)
        target_unknown = (menu is not None and any(not item.ok and item.quality is Quality.MASKED for item in pair)
                          and all(item.ok or item.quality is Quality.MASKED for item in pair))
        if target_unknown:  # l'un ou l'autre coupé : le couple est inconnu, jamais un bloc sans type
            del needed["target_block"], needed["target_type"]
        # Écran du lit (E8.4, essai en jeu du 2026-12-16) : F3 n'y montre plus la ligne du bloc visé (``unreadable``) et
        # l'historique du chat peut recouvrir sa colonne gauche (position, angles, dimension ``masked``). Ces champs,
        # seulement quand leur qualité est ``masked`` ou ``unreadable``, sont transmis inconnus (``None``) : l'écran du
        # lit lui-même (bouton « Leave Bed ») est la preuve du coucher. ``stale`` et ``inconsistent`` refusent toujours,
        # et toute autre interface est inchangée. Même règle pour l'établi et le four (E8.5, essai en jeu du
        # 2026-12-16) : leur panneau recouvre la colonne de F3 ; l'interface reconnue (cases, titre, empreinte) et le
        # bloc ouvert par le moteur sont la preuve, les champs masqués restent inconnus (jamais devinés). La vue de
        # jeu et l'écran du coffre sont inchangés.
        bed_unknown = set()
        if self.interface.ok and self.interface.value in UNDER_MENU_UNKNOWN:
            bed_unknown = {name for name in ("position", "yaw", "pitch", "dimension", "stationary", "empty_hands")
                           if name in needed and not needed[name].ok
                           and needed[name].quality in (Quality.MASKED, Quality.UNREADABLE)}
            pair_bad = [item for item in pair if not item.ok]
            if pair_bad and all(item.quality in (Quality.MASKED, Quality.UNREADABLE) for item in pair_bad):
                bed_unknown |= {"target_block", "target_type"}
            for name in bed_unknown:
                needed.pop(name, None)
        if menu is not None:
            needed["menu.kind"] = menu.kind
        _require(needed)
        # Lecture composée : les champs repris datent de ``carried_since`` (âge borné par ``ScreenControl._adopt``) ;
        # position, regard et bloc visé restent exigés de la trame de l'observation.
        carried = self.captured_at if self.carried_since is None else min(self.captured_at, self.carried_since)
        stale = [name for name, item in needed.items() if item.captured_at is not None
                 and item.captured_at < (carried if name in CARRIED_FIELDS else self.captured_at)]
        if stale:
            raise ScreenUncertain("stale", "Un champ provient d'une trame antérieure à l'observation.", stale)

        interface = _valid(self.interface, "interface",
                           lambda v: isinstance(v, Interface) and v is not Interface.UNKNOWN)
        if menu is not None and menu.kind.value is not interface:
            raise ScreenUncertain("inconsistent", "Le type de menu contredit l'interface.", ["menu.kind"])
        if (menu is not None) == (interface is Interface.WORLD) or menu is None and interface is Interface.CHEST:
            raise ScreenUncertain("inconsistent", "Présence du menu incohérente avec l'interface.", ["menu"])
        position = (None if "position" in bed_unknown
                    else tuple(float(v) for v in _valid(world.position, "position", lambda v: vector(v, 3))))
        yaw = None if "yaw" in bed_unknown else float(_valid(world.yaw, "yaw", _angle(180)))
        pitch = None if "pitch" in bed_unknown else float(_valid(world.pitch, "pitch", _angle(90)))
        dimension = None if "dimension" in bed_unknown else _valid(
            world.dimension, "dimension", lambda v: isinstance(v, str) and DIMENSION.fullmatch(v))
        if self.field_is_current(world.phase):
            _valid(world.phase, "phase", lambda v: v in ("jour", "nuit"))
        stationary = None if "stationary" in bed_unknown else _valid(world.stationary, "stationary", _boolean)
        hands_unknown = hands_unknown or "empty_hands" in bed_unknown
        hands = None if hands_unknown else _valid(world.empty_hands, "empty_hands", _boolean)
        target_unknown = target_unknown or "target_block" in bed_unknown
        target = None if target_unknown else _valid(world.target_block, "target_block", _optional(_block))
        target = None if target is None else tuple(target)
        target_type = None if target_unknown else _valid(
            world.target_type, "target_type", _optional(lambda v: isinstance(v, str) and v != ""))
        target_partner = None
        if target_type == "chest":
            _require({"target_chest_partner": world.target_chest_partner})
            target_partner = _valid(world.target_chest_partner, "target_chest_partner", _optional(_block))
            target_partner = None if target_partner is None else tuple(target_partner)
        day_tick = world.day_tick.value if (self.field_is_current(world.day_tick) and type(world.day_tick.value) is int
                                            and 0 <= world.day_tick.value < DAY_LENGTH) else None
        phase = self.confirmed_phase()
        reading = Reading(position, yaw, pitch, dimension,
                          phase, SCREEN_NAME.get(interface, "autre"), stationary, hands, target, day_tick)

        chest = player = centers = open_chest = open_partner = unidentified = None
        cursor_empty = False  # inconnu : le sens sûr
        menu_id = None
        used = dict(needed)
        used["phase"] = world.phase if phase is not None else NOT_READ
        if menu is not None:
            cursor_empty = menu.cursor_empty.value if menu.cursor_empty.ok and type(menu.cursor_empty.value) is bool \
                else False
            used["menu.cursor_empty"] = menu.cursor_empty
            menu_id = menu.fingerprint or None
            if interface is Interface.CHEST:
                if not menu_id:
                    raise ScreenUncertain("inconsistent", "Menu sans empreinte.", ["menu.fingerprint"])
                chest, player, centers, unidentified = _split_slots(menu.slots, width, height, thumbnails)
                open_chest, open_partner = _open_chest(menu, chest, unidentified)
                used["menu.open_chest"] = menu.open_chest

        metadata = {
            "window": self.window.title, "focused": self.window.foreground and not self.window.minimized,
            "hwnd": self.window.hwnd, "pid": self.window.pid, "integrated": False,
            "menu_id": menu_id, "menu_revision": 0 if menu_id else None,
            "menu_slot_centers": centers, "target_chest_partner": target_partner,
            "open_chest_partner": open_partner,
            "provenance": {name: [item.source.value, item.confidence] for name, item in sorted(used.items())},
        }
        if interface is Interface.WORLD and world.vitals is not None:
            # Barres de survie (lot A, additif v1) : présente seulement en vue de jeu quand au moins une barre est lue.
            from .screen_vitals import vitals_dict  # import local : screen_vitals dépend de ce module

            vitals = vitals_dict(world.vitals)
            if vitals is not None:
                metadata["vitals"] = vitals
        return Observation(session_id=self.session_id, tick=self.seq, reading=reading,
                           captured_at=self.captured_at, size=(width, height), target_type=target_type,
                           open_chest=open_chest, chest_slots=chest, player_slots=player,
                           cursor_empty=cursor_empty, metadata=metadata, unidentified=unidentified,
                           menu_kind=None if interface is Interface.WORLD else interface.value)

    def field_is_current(self, field):
        return field.ok and field.captured_at is not None and field.captured_at >= self.captured_at

    def confirmed_phase(self):
        """Phase transférable au moteur si le recoupement provient de la même rafale."""
        phase, tick = self.world.phase, self.world.day_tick
        if (self.field_is_current(phase) and self.field_is_current(tick)
                and phase.source is Source.DERIVED and tick.source is Source.DERIVED
                and phase.captured_at == tick.captured_at and phase.value == phase_for_tick(tick.value)):
            return phase.value
        return None


def tick_margin(tick):
    """Marge (ticks) autour d'un compteur estimé : deux intervalles de capture aux bornes, arrondi d'un tick et 1 % de
    dérive nominale. Une hypothèse de simulation en l'absence de TPS observé."""
    return 2 * MAX_PHASE_FRAME_GAP * TICKS_PER_SECOND + 1 + tick * 0.01


def phase_for_tick(tick):
    """Fenêtres prudentes selon le compteur estimé, à recouper avec le ciel."""
    if type(tick) is not int or not 0 <= tick < DAY_LENGTH:
        return None
    margin = tick_margin(tick)
    if tick + margin < DAY_END:
        return "jour"
    if SLEEP_START + margin <= tick <= SLEEP_END - margin:
        return "nuit"
    return None


def _require(named):
    bad = [(name, item) for name, item in named.items() if not item.ok]
    if bad:
        worst = min(bad, key=lambda pair: SEVERITY.index(pair[1].quality))[1].quality
        names = [name for name, item in bad]
        raise ScreenUncertain(worst.value, f"Champs non validés ({worst.value}) : {', '.join(names)}.", names)


def _valid(item, name, check):
    """Valeur d'un champ OK après validation de format ; sinon ScreenUncertain (jamais de correction)."""
    try:
        good = item.ok and bool(check(item.value))
    except Uncertain:
        good = False
    if not good:
        raise ScreenUncertain("unreadable", f"Valeur illisible ou hors format : {name}.", [name])
    return item.value


def _boolean(value):
    return type(value) is bool


def _angle(limit):
    def check(value):
        return type(value) in (int, float) and math.isfinite(value) and -limit <= value <= limit
    return check


def _block(value):
    return isinstance(value, (tuple, list)) and len(value) == 3 and all(type(v) is int for v in value)


def _optional(check):
    return lambda value: value is None or check(value)


def _stack(slot):
    """(item, nombre), None si vide, ``False`` si la case n'est pas validée."""
    if not (slot.item.ok and slot.count.ok):
        return False
    item, count = slot.item.value, slot.count.value
    if item is None:
        return None if count in (None, 0) else False
    if not isinstance(item, str) or not ITEM.fullmatch(item) or type(count) is not int or count <= 0:
        return False
    return item, count


def _split_slots(slots, width, height, thumbnails=None):
    total = len(slots)
    size = total - PLAYER_SLOTS
    if size not in CHEST_SIZES or [slot.index for slot in slots] != list(range(total)):
        raise ScreenUncertain("inconsistent", "Cases du menu : nombre ou indices incohérents.", ["menu.slots"])
    centers = tuple(tuple(slot.center) for slot in slots)
    if (len(set(centers)) != total or any(len(c) != 2 or type(c[0]) is not int or type(c[1]) is not int
                                          or not 3 <= c[0] <= width - 4 or not 3 <= c[1] <= height - 4
                                          for c in centers)):
        raise ScreenUncertain("inconsistent", "Centres de cases dupliqués ou hors fenêtre.", ["menu.slots"])
    stacks = [_stack(slot) for slot in slots]
    # Une case non lue rend tout le groupe inconnu : jamais None pour une case (ce serait « vide »). Une pile non
    # identifiée (lot ID3) rend aussi le champ public inconnu, mais sa vue complète passe par le marqueur interne.
    chest, chest_view = _group(slots[:size], stacks[:size], thumbnails)
    player, player_view = _group(slots[size:], stacks[size:], thumbnails)
    marker = None
    if chest_view is not None or player_view is not None:
        marker = Unidentified(chest_view, player_view,
                              _confirmed(slots[:size], chest if chest is not None else chest_view),
                              _confirmed(slots[size:], player if player is not None else player_view))
    return chest, player, centers, marker


def _group(slots, stacks, thumbnails):
    """``(champ public, vue complète)`` d'un groupe de cases.

    Champ public : le tuple des piles quand toutes les cases sont lues et identifiées, sinon ``None``. Vue complète :
    ``None`` sauf si le groupe ne contient, hors cases vides et piles identifiées, que des piles non identifiées ; elle
    a alors une entrée par case (``None``, ``(objet, quantité)`` ou ``UnidentifiedStack``)."""
    if all(stack is not False for stack in stacks):
        return tuple(stacks), None
    if thumbnails is None:
        return None, None
    view = []
    for slot, stack in zip(slots, stacks, strict=True):
        if stack is False:
            stack = unidentified_stack(slot, thumbnails.get(slot.index))
            if stack is None:  # case non lue : le groupe reste inconnu
                return None, None
        view.append(stack)
    return None, tuple(view)


def _confirmed(slots, entries):
    """Positions des piles identifiées dont un gabarit (S1) concorde : ``Field.candidates`` contient l'objet."""
    if entries is None:
        return frozenset()
    return frozenset(i for i, (slot, entry) in enumerate(zip(slots, entries, strict=True))
                     if isinstance(entry, tuple) and slot.item.candidates is not None
                     and entry[0] in slot.item.candidates)


# Motifs de non-identification (lot ID3) lus dans la preuve d'un champ inconnu du lecteur d'icônes ; les préfixes sont
# ceux de ``screen_templates`` (``identity_ambiguous`` : plusieurs gabarits, ``identity_conflict`` : désaccord avec
# l'empreinte apprise, ``identity_insufficient`` : trop peu de texels). Sans préfixe : ``unmatched`` si le lecteur par
# gabarits a lu la case sans trouver de gabarit, sinon ``unknown`` (jamais apprise, aucun lecteur, illisible).
IDENTITY_PREFIXES = ("identity_ambiguous", "identity_conflict", "identity_insufficient")
UNIDENTIFIED_REASONS = ("ambiguous", "conflict", "insufficient", "unmatched", "unknown")


ANIMATED_PREFIX = "animated:"  # début de la preuve d'une pile à reflet animé : ``animated:<signature de silhouette>``


def animated_token(item):
    """Jeton ``animated:<signature>`` d'une pile lue à reflet animé (``MatchStatus.ANIMATED``), sinon ``None``. La
    signature est celle de sa silhouette : stable d'une trame à l'autre alors que la vignette varie avec le reflet."""
    evidence = getattr(item, "evidence", "")
    if isinstance(evidence, str) and not getattr(item, "ok", True) and evidence.startswith(ANIMATED_PREFIX):
        return evidence.split(" ", 1)[0]
    return None


def unidentified_reason(item):
    """Motif (``UNIDENTIFIED_REASONS``) d'une pile inconnue d'après le champ de son objet."""
    for prefix in IDENTITY_PREFIXES:
        if item.evidence.startswith(prefix):
            return prefix.removeprefix("identity_")
    return "unmatched" if item.candidates == () else "unknown"


def unidentified_stack(slot, thumbnail):
    """``UnidentifiedStack`` d'une case **occupée** dont la quantité et la vignette sont lues et dont l'objet est
    inconnu (``UNREADABLE``), sinon ``None`` (case non lue, vide ou identifiée). Même exigence qu'une pile anonyme de
    ``screen_actions.slot_contents`` : la vignette prouve visuellement que la pile reste la même."""
    item, count = slot.item, slot.count
    if (item.ok or item.quality is not Quality.UNREADABLE or not count.ok or type(count.value) is not int
            or count.value <= 0 or not thumbnail):
        return None
    return UnidentifiedStack(count.value, unidentified_reason(item), item.candidates)


def slot_census(menu, thumbnails):
    """Dénombrement des cases occupées d'un menu : ``{identified, unidentified, unread, by_reason}``. Les cases vides
    ne comptent pas. Sans coordonnées ni objets : sert au contexte public (``context.observation.identity``)."""
    census = {"identified": 0, "unidentified": 0, "unread": 0}
    reasons = dict.fromkeys(UNIDENTIFIED_REASONS, 0)
    for slot in menu.slots:
        stack = _stack(slot)
        if stack is None:
            continue
        if stack is not False:
            census["identified"] += 1
            continue
        pile = unidentified_stack(slot, thumbnails.get(slot.index))
        if pile is None:
            census["unread"] += 1
        else:
            census["unidentified"] += 1
            reasons[pile.reason] += 1
    census["by_reason"] = {name: count for name, count in reasons.items() if count}
    return census


def _open_chest(menu, chest, unidentified=None):
    chest_field, partner_field = menu.open_chest, menu.open_chest_partner
    if not (chest_field.ok and chest_field.value is not None and partner_field.ok):
        return None, None  # identité inconnue : le moteur n'offre pas transfer_exact
    block, partner = chest_field.value, partner_field.value
    if not _block(block) or partner is not None and not _block(partner):
        raise ScreenUncertain("unreadable", "Identité du coffre ouvert hors format.", ["menu.open_chest"])
    view = chest if chest is not None else unidentified.chest if unidentified is not None else None
    if view is not None and len(view) != (54 if partner is not None else 27):
        raise ScreenUncertain("inconsistent", "La taille du coffre ne correspond pas au menu.", ["menu.open_chest"])
    return tuple(block), None if partner is None else tuple(partner)


def jsonable(value):
    """Représentation JSON stable (enums par valeur, tuples en listes) ; flottants non finis refusés."""
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        # ``Field.candidates`` (lot ID3) n'apparaît que renseigné : la forme des lectures existantes ne change pas.
        return {f.name: jsonable(getattr(value, f.name)) for f in fields(value)
                if not (f.name == "candidates" and isinstance(value, Field) and value.candidates is None)
                and not (f.name in ("hotbar", "vitals") and isinstance(value, WorldReading))}
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise Uncertain("Valeur non finie, non sérialisable.")
    return value

