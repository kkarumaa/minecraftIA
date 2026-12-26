"""Politique du backend d'observation par écran (lot L6, sections 4.3 et 5 de docs/observation-ecran.md).

Fonctions pures, sans Windows ni entrée : elles décident (a) quelles capacités le backend écran peut offrir
et pourquoi les autres sont retirées, (b) si un clic est permis à un instant donné. Dans le doute, elles
refusent (aucune entrée n'est envoyée sans accord explicite). Les seuils sont ceux des décisions Q7 et
restent réglables dans ``ScreenPolicy`` ; ils sont à qualifier en jeu.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from .engine import DEFAULT_NAMES
from .screen_contracts import CursorState, Rect, WindowIdentity
from .screen_observation import (
    BLOCKING_PROBLEMS,
    UNSUPPORTED_SCREENS,
    Interface,
    MenuReading,
    Problem,
    Quality,
    ScreenObservation,
    unidentified_stack,
)
from .screen_profile import ClientProfile, ProfileReason
from .state import Uncertain

# Écart (px d'interface) entre la dernière rangée du conteneur et l'inventaire du joueur d'un coffre : 13 d'après
# ChestMenu vanilla (85 - (18 + 3 x 18)), à qualifier sur 1.20.6 ; paramétrable dans ``standard_container_geometry``.
CONTAINER_GAP = 13

UNSUPPORTED_INTERFACES = UNSUPPORTED_SCREENS

# Repli : titres de coffre en anglais et en français, utilisés SEULEMENT quand le fichier de langue du client n'est pas
# lisible (``policy_from_language`` le signale par un ``Problem``). Ils ne décrivent ni la langue ni le pack réels du
# client : en fonctionnement normal, les titres viennent de ``container.chest`` et ``container.chestDouble``.
FALLBACK_STANDARD_TITLES = frozenset({"Chest", "Large Chest", "Coffre", "Grand coffre"})
LANG_CHEST_KEYS = ("container.chest", "container.chestDouble")
# Le menu d'un bateau à coffre porte le nom du bateau (vu en jeu : « Oak Boat with Chest »), pas celui d'un coffre.
LANG_CHEST_BOAT = re.compile(r"(?:item|entity)\.[a-z0-9_.-]+\.(?:[a-z0-9_]+_)?chest_(?:boat|raft)")


class CapabilityReason(StrEnum):
    """Motifs de retrait propres à l'observation (ceux du profil sont ``ProfileReason``)."""

    REDUCED_DEBUG_INFO = "reduced_debug_info"
    F3_CLOSED = "f3_closed"
    WINDOW_MINIMIZED = "window_minimized"
    INTERFACE_UNREADABLE = "interface_unreadable"
    UNSUPPORTED_INTERFACE = "unsupported_interface"
    UNREADABLE = "unreadable"
    MASKED = "masked"
    STALE = "stale"
    INCONSISTENT = "inconsistent"


class ClickMotif(StrEnum):
    """Résultat de ``click_permission`` : ``ALLOWED`` ou le motif de refus (aucune entrée n'est envoyée)."""

    ALLOWED = "allowed"
    AMBIGUOUS = "ambiguous"  # donnée absente ou invalide : refus par défaut
    PROFILE_BLOCKED = "profile_blocked"  # raccourcis, échelle ou format inconnus
    REDUCED_DEBUG_INFO = "reduced_debug_info"
    OBSERVATION_BLOCKED = "observation_blocked"  # problème bloquant (périmé, incohérent)
    WINDOW_CHANGED = "window_changed"
    WINDOW_NOT_FOREGROUND = "window_not_foreground"
    INTERFACE_NOT_EXPECTED = "interface_not_expected"
    INTERFACE_CLOSED = "interface_closed"  # la confirmation ne montre plus l'interface lue
    PLUGIN_MENU_UNKNOWN = "plugin_menu_unknown"
    GEOMETRY_NOT_STANDARD = "geometry_not_standard"
    FRAMES_INSUFFICIENT = "frames_insufficient"
    FRAMES_DISCORDANT = "frames_discordant"  # empreinte, cases ou vignette différentes
    STALE_CAPTURE = "stale_capture"
    CURSOR_HIDDEN = "cursor_hidden"
    CURSOR_OUTSIDE_CELL = "cursor_outside_cell"
    NOT_A_CELL_CENTER = "not_a_cell_center"
    HOLD_TOO_LONG = "hold_too_long"
    WORLD_CLICK_FORBIDDEN = "world_click_forbidden"
    NUMBER_KEY_TRANSFER_REFUSED = "number_key_transfer_refused"
    PARKED_RECHECK_MISSING = "parked_recheck_missing"  # relecture curseur garé absente, mal placée ou invalide
    CONTENT_CHANGED = "content_changed"  # la case n'est plus celle qui a été lue curseur garé


@dataclass(frozen=True)
class ScreenPolicy:
    """Seuils de départ (Q7, à qualifier en jeu) et paramètres de la garde du clic."""

    max_capture_age: float = 0.250  # s, de la trame de confirmation à l'appui
    min_frames: int = 2  # trames concordantes (lecture + confirmation)
    max_hold: float = 0.080  # s, maintien d'un appui ; relâchement garanti par l'appelant
    world_click_allowed: bool = False  # aucun clic gauche dans le monde sans capacité de destruction
    expected_interface: Interface = Interface.CHEST
    # Titres des conteneurs standard : dépendent de la langue du client (``policy_from_language``) ; la valeur par
    # défaut n'est que le repli ``FALLBACK_STANDARD_TITLES``.
    standard_titles: frozenset[str] = FALLBACK_STANDARD_TITLES
    # Q10 : titres de menus de plugin acceptés (clé facultative ``screen.plugin_titles``) ; vide = refus par défaut.
    plugin_title_allowlist: frozenset[str] = frozenset()
    # Faille « lecture garée / survol » (L7) : exige une relecture curseur garé, intercalée entre deux trames
    # survolées, identique à la lecture. ``False`` par défaut seulement pour la compatibilité des appelants
    # antérieurs à L7 ; le backend d'observation construit toujours ``ScreenPolicy.strict()``.
    require_parked_recheck: bool = True

    def __post_init__(self):
        if (not isinstance(self.max_capture_age, (int, float)) or self.max_capture_age <= 0
                or not isinstance(self.max_hold, (int, float)) or self.max_hold <= 0
                or type(self.min_frames) is not int or self.min_frames < 2
                or type(self.require_parked_recheck) is not bool):
            raise Uncertain("Politique d'écran invalide : seuils positifs et au moins 2 trames exigés.")
        object.__setattr__(self, "standard_titles", frozenset(self.standard_titles))
        object.__setattr__(self, "plugin_title_allowlist", frozenset(self.plugin_title_allowlist))

    @classmethod
    def strict(cls, **changes):
        """Politique du chemin réel : la relecture curseur garé est exigée avant tout clic de case."""
        return cls(**{**changes, "require_parked_recheck": True})


def standard_titles_from_lang(lang: Mapping) -> frozenset:
    """Titres de coffre simple et double dans la langue du client (``container.chest``, ``container.chestDouble``),
    et noms des bateaux à coffre qu'elle connaît, moddés compris.

    ``Uncertain`` si le fichier de langue n'est pas un objet de chaînes ou ne porte pas ces clés : un titre n'est jamais
    reconstitué ni traduit.
    """
    if not isinstance(lang, Mapping):
        raise Uncertain("Fichier de langue : un objet de chaînes est attendu.")
    titles = []
    for key in LANG_CHEST_KEYS:
        value = lang.get(key)
        if not isinstance(value, str) or not value.strip() or "%" in value:
            raise Uncertain(f"Fichier de langue : clé {key} absente ou inutilisable.")
        titles.append(value.strip())
    titles += [value.strip() for key, value in lang.items()
               if isinstance(key, str) and LANG_CHEST_BOAT.fullmatch(key)
               and isinstance(value, str) and value.strip() and "%" not in value]
    return frozenset(titles)


def policy_from_language(lang, *, plugin_titles=(), base=None):
    """``(politique, problèmes)`` : ``base`` (``ScreenPolicy.strict()`` par défaut) dont les titres standard viennent du
    fichier de langue ``lang`` (mapping, ou ``None`` si la langue n'est pas lisible) et dont la liste blanche de
    plugins est ``plugin_titles``. Sans langue exploitable, les titres sont ``FALLBACK_STANDARD_TITLES`` et un
    ``Problem`` ``policy.standard_titles`` le signale (``masked`` si aucune langue n'est disponible, ``unreadable`` si
    elle l'est mais inutilisable) ; la politique reste utilisable, la garde du clic et ses exigences sont inchangées.
    """
    base = ScreenPolicy.strict() if base is None else base
    problems = ()
    try:
        if lang is None:
            raise Uncertain("aucun fichier de langue lisible")
        titles = standard_titles_from_lang(lang)
    except Uncertain as error:
        titles = FALLBACK_STANDARD_TITLES
        code = "masked" if lang is None else "unreadable"
        problems = (Problem(code, "policy.standard_titles",
                            f"titres de coffre de repli (anglais, français) : {error}"),)
    return replace(base, standard_titles=titles, plugin_title_allowlist=frozenset(plugin_titles)), problems


# ---------------------------------------------------------------------------------------------------
# (a) Masque de capacités
# ---------------------------------------------------------------------------------------------------

WORLD_FIELDS = ("position", "yaw", "pitch", "dimension", "stationary")
PHASE_FIELDS = WORLD_FIELDS + ("phase",)
TARGET_FIELDS = ("target_block", "target_type", "empty_hands")
F3_FIELDS = frozenset({"position", "yaw", "pitch", "dimension", "target_block", "target_type"})
REQUIRED = {
    "walk": PHASE_FIELDS,
    "open": PHASE_FIELDS + TARGET_FIELDS,
    "sleep": PHASE_FIELDS + TARGET_FIELDS + ("day_tick",),
    "close": WORLD_FIELDS + ("menu.cursor_empty",),
    "transfer_exact": PHASE_FIELDS + ("menu.cursor_empty", "menu.slots", "menu.open_chest"),
}
RESTORES = {
    ProfileReason.UNKNOWN_KEYS: "Rendre options.txt lisible : les raccourcis ne sont jamais supposés.",
    ProfileReason.UNREADABLE_SCALE: "Obtenir une échelle d'interface mesurée et calculée en accord.",
    ProfileReason.UNKNOWN_FORMAT: "Identifier la version du client (profil de format F3 connu).",
    CapabilityReason.REDUCED_DEBUG_INFO: "Désactiver reducedDebugInfo (joueur ou serveur) ; sinon observation seule.",
    CapabilityReason.F3_CLOSED: "Afficher F3 (le moteur peut l'ouvrir par la touche lue dans options.txt).",
    CapabilityReason.WINDOW_MINIMIZED: "Restaurer la fenêtre du jeu.",
    CapabilityReason.INTERFACE_UNREADABLE: "Obtenir une lecture lisible du type d'interface.",
    CapabilityReason.UNSUPPORTED_INTERFACE: "Revenir à la vue de jeu ou à un coffre.",
    CapabilityReason.UNREADABLE: "Obtenir une nouvelle lecture lisible (zone non recouverte).",
    CapabilityReason.MASKED: "Rendre l'information visible à l'écran.",
    CapabilityReason.STALE: "Obtenir une nouvelle observation distincte.",
    CapabilityReason.INCONSISTENT: "Obtenir une nouvelle observation cohérente.",
}


@dataclass(frozen=True)
class CapabilityRemoval:
    """Capacité retirée : forme de chaque entrée de la future clé additive ``context.observation``."""

    name: str
    missing: tuple[str, ...]  # observation(s) manquante(s)
    reason: str
    restores: str

    def to_dict(self):
        return {"name": self.name, "missing": list(self.missing), "reason": self.reason,
                "restores": self.restores}


PHASE_GATED = frozenset({"walk", "open", "transfer_exact"})  # retirées faute de phase tant que le jour est exigé


def capability_mask(observation, profile, names=None, require_day=True, thumbnails=None):
    """Capacités retirées (``CapabilityRemoval``) pour une observation de rapport et un profil.

    ``require_day`` (clé de session du même nom, ``True`` par défaut) : avec ``False``, ``walk``, ``open`` et
    ``transfer_exact`` ne sont plus retirées faute de phase confirmée ; ``sleep`` garde ses exigences (phase et
    ``day_tick``).

    ``thumbnails`` (lot ID3, ``{indice: vignette}`` de la même lecture ; ``None`` : identification par gabarits non
    active) : une case occupée dont la quantité et la vignette sont lues et dont seul l'objet est inconnu (pile non
    identifiée) ne retire plus ``menu.slots`` ; une case non lue le retire toujours. Sans ``thumbnails``, toute case
    dont l'objet est inconnu retire la capacité (comportement antérieur).

    Ordre de priorité : profil bloquant (options.txt illisible ⇒ aucune action de jeu, Q5), reducedDebugInfo
    (observation seule, Q6), fenêtre réduite, interface, puis champs requis par capacité. Une capacité
    absente du résultat n'est pas retirée par cette politique (la configuration de session s'applique ensuite).
    """
    names = DEFAULT_NAMES if names is None else tuple(names)
    global_cause = _global_cause(observation, profile)
    if global_cause is not None:
        missing, reason = global_cause
        return tuple(CapabilityRemoval(name, missing, str(reason), RESTORES[reason]) for name in names)
    removals = []
    for name in names:
        missing, reason = _missing(observation, name, require_day, thumbnails)
        if missing:
            restores = RESTORES[reason]
            if set(missing) <= {"phase", "day_tick"}:
                restores = "Observer le ciel et une suite continue depuis un réveil pour confirmer la phase requise."
            removals.append(CapabilityRemoval(name, missing, str(reason), restores))
    return tuple(removals)


def observation_context(removals, names=None, require_day=None):
    """Valeur de ``context.observation`` du protocole v1 (additive, présente seulement avec le backend écran).
    ``require_day`` non ``None`` ajoute la règle de session effective (clé additive ``require_day``)."""
    names = DEFAULT_NAMES if names is None else tuple(names)
    removed = {r.name for r in removals}
    available = [name for name in names if name not in removed]
    context = {"mode": "actions" if available else "observe_only", "available": available,
               "removed": [r.to_dict() for r in removals]}
    if require_day is not None:
        context["require_day"] = require_day
    return context


def _global_cause(observation, profile):
    reasons = profile.reasons
    if reasons:
        first = reasons[0]
        missing = {ProfileReason.UNKNOWN_KEYS: "profile.key_codes",
                   ProfileReason.UNREADABLE_SCALE: "profile.gui_scale",
                   ProfileReason.UNKNOWN_FORMAT: "profile.version"}[first]
        return (missing,), first
    codes = {p.code for p in observation.problems}
    if (profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True
            or CapabilityReason.REDUCED_DEBUG_INFO in codes):
        return ("world.position", "world.target_block", "world.target_type"), CapabilityReason.REDUCED_DEBUG_INFO
    if observation.window.minimized:
        return ("window",), CapabilityReason.WINDOW_MINIMIZED
    interface = observation.interface
    if not interface.ok or interface.value is Interface.UNKNOWN:
        return ("interface",), CapabilityReason.INTERFACE_UNREADABLE
    no_menu = observation.menu is None and interface.value is not Interface.WORLD
    if interface.value in UNSUPPORTED_INTERFACES or no_menu:
        return ("interface",), CapabilityReason.UNSUPPORTED_INTERFACE
    blocking = [p for p in observation.problems if p.code in BLOCKING_PROBLEMS]
    if blocking:
        return tuple(p.field for p in blocking), CapabilityReason(blocking[0].code)
    return None


def _missing(observation, name, require_day=True, thumbnails=None):
    world, menu = observation.world, observation.menu
    codes = {p.code for p in observation.problems}
    missing, worst = [], None
    required = REQUIRED.get(name, WORLD_FIELDS)
    if (name == "close" and observation.interface.ok
            and observation.interface.value in (Interface.CRAFTING, Interface.FURNACE)):
        # Le panneau de l'établi ou du four recouvre F3 : seule la fermeture du menu, preuve par le curseur vide lu dans
        # le menu, reste exigée (E8.5, essai en jeu du 2026-12-16). Le coffre et la vue de jeu sont inchangés.
        required = ("menu.cursor_empty",)
    for field_name in required:
        if field_name == "phase" and not require_day and name in PHASE_GATED:
            continue
        quality = (_phase_quality(observation, name, field_name) if field_name in {"phase", "day_tick"}
                   else _quality(world, menu, field_name, thumbnails))
        if quality is Quality.OK:
            continue
        missing.append(field_name)
        worst = _worse(worst, _reason(field_name, quality, codes))
    return tuple(missing), worst


def _phase_quality(observation, name, field_name):
    item = getattr(observation.world, field_name)
    if not item.ok:
        return item.quality
    if not observation.field_is_current(item):
        return Quality.STALE
    phase = observation.confirmed_phase()
    if field_name == "day_tick" and phase is not None:
        return Quality.OK  # le compteur est exploitable même quand il confirme le jour
    if (phase is None or phase != "jour" and name in {"open", "transfer_exact"}
            or phase != "nuit" and name == "sleep"):
        return Quality.MASKED
    return Quality.OK


def _quality(world, menu, field_name, thumbnails=None):
    if field_name.startswith("menu."):
        if menu is None:  # menu non ouvert : état passager, pas une limite du backend
            return Quality.OK
        if field_name == "menu.slots":
            bad = [s for s in menu.slots if not (s.item.ok and s.count.ok)
                   and (thumbnails is None or unidentified_stack(s, thumbnails.get(s.index)) is None)]
            return Quality.UNREADABLE if bad or not menu.slots else Quality.OK
        return getattr(menu, field_name.split(".", 1)[1]).quality
    return getattr(world, field_name).quality


def _reason(field_name, quality, codes):
    if quality is Quality.MASKED and field_name in F3_FIELDS:
        if CapabilityReason.REDUCED_DEBUG_INFO in codes:
            return CapabilityReason.REDUCED_DEBUG_INFO
        return CapabilityReason.F3_CLOSED
    return CapabilityReason(quality.value)


_SEVERITY = (CapabilityReason.INCONSISTENT, CapabilityReason.STALE, CapabilityReason.UNREADABLE,
             CapabilityReason.REDUCED_DEBUG_INFO, CapabilityReason.F3_CLOSED, CapabilityReason.MASKED)


def _worse(current, candidate):
    if current is None:
        return candidate
    return min(current, candidate, key=_SEVERITY.index)


# ---------------------------------------------------------------------------------------------------
# (b) Garde du clic
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ClickConfirmation:
    """Ce que L7 extrait d'une trame de confirmation, postérieure à la lecture, avant l'appui."""

    seq: int
    captured_at: float  # time.monotonic() de la trame
    window: WindowIdentity
    interface: Interface
    menu_fingerprint: str
    slot_centers: tuple[tuple[int, int], ...]
    thumbnail: bytes | str | None  # empreinte ou pixels de la case visée ; None = non lue
    # Relecture curseur garé (L7) : trame prise curseur hors de la case visée, intercalée entre deux trames
    # survolées. ``thumbnail`` est alors l'empreinte de la case non survolée, à comparer à celle de la lecture.
    parked: bool = False
    cursor_xy: tuple[int, int] | None = None  # curseur système sur cette trame (pixels client)
    # Garde en un passage (10.77) : la référence garée est la trame de la lecture elle-même (``seq`` et ``captured_at``
    # de l'observation, curseur hors de la case). Elle ouvre la liste des confirmations et ne compte pas comme une
    # trame distincte ; les trames survolées qui la suivent sont vérifiées contre ses pixels sous le voile mesuré.
    reference: bool = False


@dataclass(frozen=True)
class ClickTarget:
    """Case visée : indice, rectangle (``LayoutModel.slot_rects``), point du clic et vignette lue."""

    slot: int
    cell: Rect
    point: tuple[int, int]
    thumbnail: bytes | str | None  # vignette de la case survolée (trames survolées)
    parked_thumbnail: bytes | str | None = None  # vignette de la même case sur la lecture curseur garé


def hotkey_transfer_permission():
    """Q8 : aucun transfert par touche numérique, quelles que soient les preuves."""
    return False, ClickMotif.NUMBER_KEY_TRANSFER_REFUSED


def click_permission(observation, cursor, now, policy, *, profile, current_window, confirmations,
                     target=None, hold=None):
    """``(autorisé, motif)`` pour un clic gauche ; refus sans entrée au moindre doute.

    ``observation`` : lecture ``ScreenObservation`` du menu. ``cursor`` : ``GetCursorInfo`` pris juste avant
    l'appui. ``now`` : ``time.monotonic()``. ``current_window`` : identité vérifiée avant l'appui.
    ``confirmations`` : trames distinctes postérieures à la lecture. ``target`` : case visée, ``None`` pour
    un clic dans le monde (refusé sauf ``policy.world_click_allowed``). ``hold`` : maintien prévu (s).
    """
    try:
        return _decide(observation, cursor, now, policy, profile, current_window, tuple(confirmations),
                       target, hold)
    except Exception:  # noqa: BLE001 - garde de sécurité : toute donnée inattendue refuse le clic
        return False, ClickMotif.AMBIGUOUS


def _refuse(motif):
    return False, motif


def _decide(observation, cursor, now, policy, profile, current_window, confirmations, target, hold):
    if not (isinstance(observation, ScreenObservation) and isinstance(cursor, CursorState)
            and isinstance(policy, ScreenPolicy) and isinstance(profile, ClientProfile)
            and isinstance(current_window, WindowIdentity)
            and isinstance(now, (int, float)) and not isinstance(now, bool)):
        return _refuse(ClickMotif.AMBIGUOUS)
    if profile.reasons:
        return _refuse(ClickMotif.PROFILE_BLOCKED)
    if (profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True
            or any(p.code == "reduced_debug_info" for p in observation.problems)):
        return _refuse(ClickMotif.REDUCED_DEBUG_INFO)
    if hold is not None and (not isinstance(hold, (int, float)) or hold <= 0 or hold > policy.max_hold):
        return _refuse(ClickMotif.HOLD_TOO_LONG)
    if any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return _refuse(ClickMotif.OBSERVATION_BLOCKED)

    interface = observation.interface
    if not interface.ok or interface.value is Interface.UNKNOWN:
        return _refuse(ClickMotif.INTERFACE_NOT_EXPECTED)
    world_click = target is None
    expected = Interface.WORLD if world_click else policy.expected_interface
    if world_click and not policy.world_click_allowed:
        return _refuse(ClickMotif.WORLD_CLICK_FORBIDDEN)
    if interface.value is Interface.WORLD and not world_click:
        return _refuse(ClickMotif.WORLD_CLICK_FORBIDDEN)  # un clic de case dans la vue de jeu partirait dans le monde
    if interface.value is not expected:
        return _refuse(ClickMotif.INTERFACE_NOT_EXPECTED)

    # Fenêtre inchangée, au premier plan, non réduite : lecture, confirmations, vérification finale.
    window = observation.window
    if not window.same_window(current_window):
        return _refuse(ClickMotif.WINDOW_CHANGED)
    for candidate in (window, current_window):
        if candidate.minimized or not candidate.foreground:
            return _refuse(ClickMotif.WINDOW_NOT_FOREGROUND)

    if not all(isinstance(item, ClickConfirmation) for item in confirmations):
        return _refuse(ClickMotif.FRAMES_INSUFFICIENT)
    distinct = sum(1 for item in confirmations if not item.reference)  # la référence est la lecture elle-même
    if distinct + 1 < policy.min_frames:
        return _refuse(ClickMotif.FRAMES_INSUFFICIENT)
    previous_seq, previous_at = observation.seq, observation.captured_at
    for position, item in enumerate(confirmations):
        if item.reference:
            if (position != 0 or not item.parked or item.seq != previous_seq or item.captured_at != previous_at):
                return _refuse(ClickMotif.FRAMES_INSUFFICIENT)  # référence hors de sa place ou autre que la lecture
        elif item.seq <= previous_seq or item.captured_at < previous_at:
            return _refuse(ClickMotif.FRAMES_INSUFFICIENT)  # trame non distincte ou antérieure
        previous_seq, previous_at = item.seq, item.captured_at
        if not item.window.same_window(window) or item.window.minimized or not item.window.foreground:
            return _refuse(ClickMotif.WINDOW_CHANGED)
        if item.interface is not expected:
            return _refuse(ClickMotif.INTERFACE_CLOSED)
    last = confirmations[-1]
    age = now - last.captured_at
    if age < 0 or age > policy.max_capture_age:
        return _refuse(ClickMotif.STALE_CAPTURE)
    if world_click:
        return True, ClickMotif.ALLOWED

    menu = observation.menu
    if menu is None or not menu.kind.ok or menu.kind.value is not expected:
        return _refuse(ClickMotif.INTERFACE_NOT_EXPECTED)
    accepted, motif = menu_acceptance(menu, profile, policy)
    if not accepted:
        return _refuse(motif)
    if not menu.fingerprint:
        return _refuse(ClickMotif.AMBIGUOUS)
    centers = tuple(tuple(slot.center) for slot in menu.slots)
    for item in confirmations:
        if item.menu_fingerprint != menu.fingerprint or tuple(map(tuple, item.slot_centers)) != centers:
            return _refuse(ClickMotif.FRAMES_DISCORDANT)

    if not isinstance(target, ClickTarget) or not 0 <= target.slot < len(menu.slots):
        return _refuse(ClickMotif.AMBIGUOUS)
    if (tuple(target.point) != target.cell.center or tuple(target.point) != centers[target.slot]):
        return _refuse(ClickMotif.NOT_A_CELL_CENTER)
    if not target.cell.within(*window.size):
        return _refuse(ClickMotif.NOT_A_CELL_CENTER)
    motif = _content_motif(policy, target, confirmations)
    if motif is not None:
        return _refuse(motif)
    if not cursor.showing or cursor.client_xy is None:
        return _refuse(ClickMotif.CURSOR_HIDDEN)
    if not target.cell.contains(cursor.client_xy):
        return _refuse(ClickMotif.CURSOR_OUTSIDE_CELL)
    return True, ClickMotif.ALLOWED


def _content_motif(policy, target, confirmations):
    """Le contenu de la case visée est-il celui qui a été lu ? ``None`` si oui, sinon le motif de refus.

    Les vignettes changent au survol (surbrillance) : la lecture complète se fait curseur garé, la visée curseur
    sur la case, et les deux ne se comparent pas pixel à pixel. Sans autre preuve, un contenu changé entre la
    lecture et le survol resterait invisible (les trames survolées s'accordent entre elles). La parade est de
    **borner le survol par deux relectures** : la séquence attendue est
    ``lecture (garée) < survol ... < relecture garée < survol ... < appui``. Le contenu est alors le même à la
    lecture et à la relecture (vignettes garées identiques) et le même avant et après la relecture (vignettes
    survolées identiques, qui sont aussi celles de la cible). Un changement entre la lecture et la fin du survol
    fausse l'une des égalités ; seul un contenu qui change et revient à l'identique entre deux trames de
    30 à 100 ms resterait invisible (résiduel documenté), et le contrôle des quantités avant et après le
    transfert le borne ensuite.
    """
    if target.thumbnail is None:
        return ClickMotif.FRAMES_DISCORDANT
    if confirmations and confirmations[0].reference:
        return _reference_motif(target, confirmations)
    flags = [item.parked for item in confirmations]
    if any(type(flag) is not bool for flag in flags):
        return ClickMotif.AMBIGUOUS
    parked_frames = [item for item in confirmations if item.parked]
    for item in confirmations:
        if item.parked:
            continue
        if item.thumbnail != target.thumbnail:
            return ClickMotif.FRAMES_DISCORDANT
        if item.cursor_xy is not None and not target.cell.contains(tuple(item.cursor_xy)):
            return ClickMotif.CURSOR_OUTSIDE_CELL
    if not parked_frames:
        return ClickMotif.PARKED_RECHECK_MISSING if policy.require_parked_recheck else None
    # Une relecture garée fournie est toujours contrôlée, même si la politique ne l'exige pas.
    first = flags.index(True)
    if first == 0 or flags[-1] or target.parked_thumbnail is None:
        return ClickMotif.PARKED_RECHECK_MISSING  # il faut un survol avant, un survol après, et la lecture garée
    if target.parked_thumbnail == target.thumbnail:
        return ClickMotif.FRAMES_DISCORDANT  # le survol ne change pas la vignette : la preuve serait vide
    for item in parked_frames:
        if item.cursor_xy is None or target.cell.contains(tuple(item.cursor_xy)):
            return ClickMotif.PARKED_RECHECK_MISSING  # la trame « garée » n'a pas le curseur hors de la case
        if item.thumbnail != target.parked_thumbnail:
            return ClickMotif.CONTENT_CHANGED
    return None


def _reference_motif(target, confirmations):
    """Garde en un passage (10.77) : ``référence garée (la lecture) < survol < survol < appui``. Remplace le couple
    (survol, relecture garée) de la séquence à trois passages par (référence, survol) : la lecture curseur garé joue le
    rôle de la relecture garée, et le contenu de la case n'est plus comparé par empreintes mais pixel à pixel (chaque
    trame survolée doit montrer l'intérieur de la case de la référence sous le voile mesuré, voir
    ``screen_menus.hovered_slot_thumbnail``). Au moins deux trames survolées distinctes restent exigées, comme les deux
    survols de la séquence d'origine ; aucun seuil n'est modifié."""
    reference, hovered = confirmations[0], confirmations[1:]
    if (not reference.parked or len(hovered) < 2 or target.parked_thumbnail is None
            or any(item.parked or item.reference for item in hovered)):
        return ClickMotif.PARKED_RECHECK_MISSING
    if reference.cursor_xy is None or target.cell.contains(tuple(reference.cursor_xy)):
        return ClickMotif.PARKED_RECHECK_MISSING  # la référence n'a pas le curseur hors de la case
    for item in hovered:
        if item.thumbnail != target.thumbnail:
            return ClickMotif.FRAMES_DISCORDANT
        if item.cursor_xy is not None and not target.cell.contains(tuple(item.cursor_xy)):
            return ClickMotif.CURSOR_OUTSIDE_CELL
    if target.parked_thumbnail == target.thumbnail:
        return ClickMotif.FRAMES_DISCORDANT  # le survol ne change pas la vignette : la preuve serait vide
    if reference.thumbnail != target.parked_thumbnail:
        return ClickMotif.CONTENT_CHANGED
    return None


def menu_acceptance(menu, profile, policy):
    """Q10 : un titre standard, ou listé dans la liste blanche, est accepté si la géométrie est standard.

    Un titre illisible ou inconnu est refusé (``plugin_menu_unknown``), même avec une géométrie standard.
    """
    if not isinstance(menu, MenuReading) or not profile.gui_scale.ok:
        return False, ClickMotif.AMBIGUOUS
    title = menu.title.value if menu.title.ok else None
    if title is None or not (title in policy.standard_titles or title in policy.plugin_title_allowlist):
        return False, ClickMotif.PLUGIN_MENU_UNKNOWN
    if not standard_container_geometry(menu.slots, profile.gui_scale.value):
        return False, ClickMotif.GEOMETRY_NOT_STANDARD
    return True, ClickMotif.ALLOWED


def standard_container_geometry(slots: Sequence, scale, gap=CONTAINER_GAP):
    """Géométrie d'un coffre standard (à qualifier) : 27 ou 54 cases puis 36 du joueur, pas de 18 × échelle.

    Conteneur en rangées de 9, inventaire du joueur 27 cases à ``gap`` (13) × échelle sous la dernière rangée, puis la
    barre rapide à 4 × échelle sous l'inventaire.
    """
    if type(scale) is not int or scale <= 0:
        return False
    total = len(slots)
    rows = (total - 36) // 9
    if total - 36 not in (27, 54) or [slot.index for slot in slots] != list(range(total)):
        return False
    centers = [tuple(slot.center) for slot in slots]
    pitch = 18 * scale
    x0, y0 = centers[0]
    for index in range(rows * 9):
        if centers[index] != (x0 + pitch * (index % 9), y0 + pitch * (index // 9)):
            return False
    inv_y = y0 + pitch * (rows - 1) + pitch + gap * scale
    for index in range(27):
        if centers[rows * 9 + index] != (x0 + pitch * (index % 9), inv_y + pitch * (index // 9)):
            return False
    hotbar_y = inv_y + 3 * pitch + 4 * scale
    return all(centers[rows * 9 + 27 + index] == (x0 + pitch * index, hotbar_y) for index in range(9))
