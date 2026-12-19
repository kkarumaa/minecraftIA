"""Adaptateur du backend d'observation par écran vers le moteur (lot L7, sections 2.3 et 2.4 de
docs/observation-ecran.md).

``ScreenAdapter`` est ce que ``Engine`` consomme comme backend d'observation : ``observe`` (une ``Observation`` du
moteur ou ``Uncertain``), ``guard``, ``capabilities`` **dynamique** (relue par ``Engine.permits`` à chaque appel, donc
aucun changement du moteur pour retirer une capacité), ``capability_limits`` et ``qualification``. ``observe_report``
rend toujours la lecture complète (diagnostic de la manageuse, journal) et ne décide aucune action ; ``context`` est la
valeur additive de ``context.observation`` (section 4.3).

Le module ne touche ni Windows ni disque : la source de trames (``FrameSource``), le profil et le lecteur d'icônes
sont injectés (``runtime/screen_observer.py`` les branche pour de bon). **Aucune entrée n'est jamais envoyée ici**,
sauf par le rappel facultatif ``parker`` fourni par l'appelant (déplacement du curseur système vers le point de
stationnement), qui doit lui-même passer par le circuit de validation des entrées (arrêt, focus, relâchement).
Sans ``parker``, les cases d'un coffre que le curseur couvre restent inconnues et ``ScreenRead.needs_parking`` ou
``Problem('cursor_not_parked')`` le disent. ``auto_park`` est désactivé par défaut : une observation qui déplacerait
le curseur au milieu d'un clic (entre le survol et l'appui) le défierait ; l'appelant demande le stationnement
explicitement par ``observe_report(park=True)`` ou ``observe_parked()``.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace

from .day_clock import DayClock
from .engine import DEFAULT_NAMES, MAX_AGE
from .screen_contracts import CapturedFrame, FrameSource
from .screen_observation import (
    BLOCKING_PROBLEMS,
    MAX_PHASE_FRAME_GAP,
    Field,
    Interface,
    Problem,
    Quality,
    Source,
    slot_census,
)
from .screen_phase import MIN_RAISED_PITCH, OVERWORLD, PhaseMemory, raised_sky
from .screen_policy import capability_mask, observation_context
from .screen_profile import ClientProfile
from .screen_reader import Memory, ReaderConfig, ScreenRead, read_screen
from .screen_vitals import vitals_dict
from .state import Uncertain

DEFAULT_BURST_GAP = 0.03  # s entre les deux trames d'une rafale (quelques dizaines de ms, Q7)
DEFAULT_PARK_SETTLE = 0.05  # s entre la fin du déplacement du curseur et la première trame de relecture
WAKE_META_TICKS = 1200  # ticks (une minute) après un réveil suivi : fenêtre de la preuve de ``reconcile``
SKY_VALIDITY = 20.0  # s : durée de validité d'une nuit lue dans le ciel pour le clic qui suit (E8.4)


@dataclass(frozen=True)
class SkyRead:
    """Lecture du ciel regard levé (``ScreenAdapter.read_sky``) : ``sky`` vaut ``"jour"``, ``"nuit"`` ou ``None`` avec
    le motif ; ``session_id`` et ``captured_at`` datent la rafale dont les deux trames s'accordent."""

    sky: str | None
    reason: str
    session_id: str | None = None
    captured_at: float | None = None
    pitch: float | None = None


class ScreenAdapter:
    """Backend d'observation par écran pour ``Engine`` (lecture seule : seul ``ScreenControl``, qui l'enveloppe, exécute
    des entrées)."""

    qualification = "screen_unqualified"

    def __init__(self, source: FrameSource, profile: ClientProfile, config: ReaderConfig, *,
                 session_prefix: str | None = None, profile_factory: Callable | None = None,
                 clock: Callable = time.monotonic, sleep: Callable = time.sleep,
                 burst_gap: float = DEFAULT_BURST_GAP, parker: Callable | None = None, auto_park: bool = False,
                 park_settle: float = DEFAULT_PARK_SETTLE, names: tuple | None = None, require_day: bool = True,
                 pause_stops_time: bool | None = None):
        if (type(require_day) is not bool or not hasattr(source, "grab") or not hasattr(source, "guard")
                or not isinstance(profile, ClientProfile)
                or not isinstance(config, ReaderConfig) or type(burst_gap) not in (int, float) or burst_gap < 0
                or type(park_settle) not in (int, float) or park_settle < 0
                or (parker is not None and not callable(parker))
                or (profile_factory is not None and not callable(profile_factory))):
            raise Uncertain("Adaptateur d'observation par écran : paramètres invalides.")
        self.source, self.profile, self.config = source, profile, config
        self.profile_factory, self.clock, self.sleep = profile_factory, clock, sleep
        self.burst_gap, self.parker, self.auto_park, self.park_settle = burst_gap, parker, auto_park, park_settle
        self.names = DEFAULT_NAMES if names is None else tuple(names)
        self.launch = uuid.uuid4().hex[:8]
        self.session_prefix = session_prefix
        self.require_day = require_day  # règle de session ``require_day`` : un coffre exige le jour confirmé
        self.memory = Memory()
        # Heure du jeu estimée (E8.4), exposée par ``context()`` (clé additive ``day_clock``). ``pause_stops_time`` :
        # ``True`` monde solo, ``False`` serveur, ``None`` inconnu (la pause élargit seulement l'incertitude).
        self.day_clock = DayClock(pause_stops_time=pause_stops_time, mono=self.clock)
        self.last_read: ScreenRead | None = None
        # Numéro de la dernière lecture hors vue de jeu (menu, chat, interface illisible) : après la fermeture d'un
        # écran, le client peut ignorer le premier mouvement de souris (constaté en direct, 10.103) ; ``ScreenControl``
        # amorce alors la souris avant le premier regard.
        self.last_menu_seq: int | None = None
        self.last_burst: tuple | None = None  # (première, seconde) trame de la dernière lecture
        self.sky_night: SkyRead | None = None  # nuit lue dans le ciel levé, valide ``SKY_VALIDITY`` s (E8.4)
        self._removals = ()
        self.last_vitals: dict | None = None  # dernières barres de survie lues en vue de jeu (lot A), avec leur date

    # -- contrat de backend de ``Engine`` ------------------------------------------------------------

    @property
    def capabilities(self):
        """Capacités offertes par la dernière lecture : relue par ``Engine.permits`` à chaque appel. Vide avant
        la première observation, ou si une cause globale (profil, F3, interface) les retire toutes."""
        if self.last_read is None:
            return ()
        removed = {removal.name for removal in self._removals}
        return tuple(name for name in self.names if name not in removed)

    def capability_limits(self, name):
        limits = {"backend": "screen",
                  "execution": "aucune : observation en lecture seule, ce backend n'envoie aucune entrée",
                  "parked_recheck": self.config.policy.require_parked_recheck}
        for removal in self._removals:
            if removal.name == name:
                limits["removed"] = removal.to_dict()
        if name == "transfer_exact":
            limits["stack"] = "Cases lues curseur garé ; clic de case précédé d'une relecture garée (section 5)."
            limits["destination"] = (
                "Une case vide lue ou des piles identiques à remplir dans l'autre inventaire ; toutes les cases de "
                "destination lues avant l'arrivée prédite.")
            limits["fill_rule"] = (
                "Règle de Minecraft modélisée : fusion dans les piles identiques non pleines (ordre des cases, inversé "
                "vers l'inventaire du joueur), puis tout le reste dans la première case vide ; sans case vide, le "
                "reste demeure dans la source.")
            limits["stack_size"] = (
                "Taille maximale de pile jamais supposée : sans valeur fiable, une pile identique n'est acceptée que "
                "si la pile entière y tient avec certitude ; sinon refus avant entrée (stack_precondition).")
            limits["proof"] = (
                "Arrivée comparée à la prédiction : somme exacte, seules les cases prédites changent, source vidée ou "
                "réduite du reste prédit ; toute autre différence suspend (other_state).")
            limits["unidentified"] = (
                "Une pile non identifiée (objet inconnu, quantité lue) n'est jamais une source ni une destination ; "
                "elle est tolérée seulement si elle ne peut pas être l'objet demandé, sinon refus item_unidentified "
                "avant toute entrée. Elle doit rester inchangée après l'action.")
        if name in {"navigate", "target"}:
            limits["phase"] = ("Un coffre exige le jour confirmé. Le lit reste accessible quelle que soit la phase."
                               if self.require_day else
                               "La session n'exige pas le jour confirmé (require_day : false) : la phase ne limite "
                               "pas l'accès à un coffre.")
        limits["require_day"] = self.require_day
        return limits

    def guard(self):
        try:
            self.source.guard()
        except Uncertain:
            self._break_phase_continuity()
            self.day_clock.interrupt()
            raise

    def observe(self, *, not_before=0.0):
        """``Observation`` du moteur, ou ``Uncertain`` (``ScreenUncertain`` avec un code) : jamais de valeur devinée."""
        read = self.observe_report(not_before=not_before)
        return self._with_sky(read.observation.to_engine(now=self.clock(), max_age=MAX_AGE,
                                                         thumbnails=self._thumbnails(read)))

    def report_since(self, since, max_age):
        """``ScreenRead`` de la dernière lecture complète publiée, mêmes conditions que ``observe_since`` ; ``None``
        sinon. Aucune capture."""
        read, burst = self.last_read, self.last_burst
        if read is None or burst is None or since is None:
            return None
        adopted = getattr(self, "adopted_at", None)
        first = burst[0].captured_at if adopted is None else adopted
        return read if first > since and 0 <= self.clock() - first <= max_age else None

    def observe_since(self, since, max_age):
        """``Observation`` du moteur tirée de la **dernière lecture complète publiée**, sans nouvelle capture, si sa
        première trame a été prise strictement après ``since`` (fin de la dernière entrée) et il y a au plus ``max_age``
        s ; sinon ``None``. Lève ``Uncertain`` comme ``observe`` si cette lecture n'est pas valide pour le moteur."""
        read = self.report_since(since, max_age)
        if read is None:
            return None
        return self._with_sky(read.observation.to_engine(now=self.clock(), max_age=MAX_AGE,
                                                         thumbnails=self._thumbnails(read)))

    def adopt(self, read, captured_at):
        """Publie ``read``, dernière lecture complète dont les champs de F3 viennent d'une lecture **réduite** distincte
        prise à ``captured_at`` (``ScreenControl._adopt``). Mémoires et rafale de la vraie lecture inchangées."""
        self.last_read, self.adopted_at = read, captured_at

    def full_age(self):
        """Âge (s) de la dernière vraie lecture complète, ou ``None``."""
        return None if self.last_burst is None else self.clock() - self.last_burst[0].captured_at

    def observe_parked(self):
        """Comme ``observe``, mais gare d'abord le curseur (via ``parker``) si des cases en dépendent."""
        read = self.observe_report(park=True)
        return self._with_sky(read.observation.to_engine(now=self.clock(), max_age=MAX_AGE,
                                                         thumbnails=self._thumbnails(read)))

    def execute(self, action, before):
        raise Uncertain("Le backend d'observation par écran n'exécute aucune entrée (lecture seule : "
                        "seul ScreenControl exécute).")

    # -- diagnostic ------------------------------------------------------------------------------------

    def observe_report(self, park=None, *, not_before=0.0, post_place_slot=None) -> ScreenRead:
        """Lecture complète (``ScreenObservation`` avec ses ``problems``), sans décision d'action.

        ``park`` : ``True`` gare le curseur si des cases en dépendent et qu'un ``parker`` existe, puis relit une seule
        fois ; ``None`` suit ``auto_park``. Le rapport est conservé pour ``capabilities`` et ``context`` même si
        ``to_engine`` refuse ensuite."""
        park = self.auto_park if park is None else park
        try:
            read = self._read(not_before=not_before, post_place_slot=post_place_slot)
            if park and read.needs_parking and read.parking_point is not None and self.parker is not None:
                self.source.guard()
                self.parker(tuple(read.parking_point))
                self.source.guard()
                read = self._read(not_before=self.clock() + self.park_settle)
        except Uncertain:
            self._break_phase_continuity()
            self.day_clock.interrupt()
            raise
        self._publish(read)
        self.day_clock.update(read)
        return read

    def read_sky(self, *, not_before=0.0):
        """Ciel lu sur une **rafale neuve** quand le regard est levé (E8.4) : ``SkyRead`` ; ``sky`` ``None`` avec le
        motif si la rafale ne le permet pas (lecture bloquante, vue autre que le jeu, dimension autre que l'Overworld,
        regard pas assez levé selon F3, fenêtre sans premier plan, trames non successives ou différentes) ou si les
        deux trames ne s'accordent pas. Lecture seule : aucune entrée."""
        read = self.observe_report(False, not_before=not_before)
        observation, burst = read.observation, self.last_burst
        if burst is None:
            return SkyRead(None, "aucune rafale lue")
        first, last = burst
        pitch = observation.world.pitch.value if observation.world.pitch.ok else None
        info = dict(session_id=observation.session_id, captured_at=last.captured_at, pitch=pitch)
        blocking = [problem for problem in observation.problems if problem.code in BLOCKING_PROBLEMS]
        if blocking:
            return SkyRead(None, f"lecture bloquante ({blocking[0].code})", **info)
        if not observation.interface.ok or observation.interface.value is not Interface.WORLD:
            return SkyRead(None, "la vue de jeu n'est pas lue", **info)
        if not observation.world.dimension.ok or observation.world.dimension.value != OVERWORLD:
            return SkyRead(None, "dimension non lue ou autre que l'Overworld", **info)
        if pitch is None or type(pitch) not in (int, float) or pitch > MIN_RAISED_PITCH:
            return SkyRead(None, "regard pas assez levé (tangage non lu par F3 ou trop bas)", **info)
        window = observation.window
        if not window.foreground or window.minimized or first.window != last.window:
            return SkyRead(None, "fenêtre sans premier plan, réduite ou modifiée", **info)
        if last.seq != first.seq + 1 or not 0 < last.captured_at - first.captured_at <= MAX_PHASE_FRAME_GAP:
            return SkyRead(None, "trames non successives ou trop espacées", **info)
        skies = {raised_sky(first.frame), raised_sky(last.frame)}
        if len(skies) != 1 or None in skies:
            return SkyRead(None, "ciel indécidable (ni jour ni nuit sur les deux trames)", **info)
        return SkyRead(skies.pop(), "ciel lu sur une rafale valide", **info)

    def attest_sky(self, sky):
        """Retient une nuit lue dans le ciel (``SkyRead`` de nuit) pour le clic de sommeil qui suit : la phase
        « nuit » et la capacité ``sleep`` ne sont alors levées que pour la même session d'observation, en vue de
        jeu, tant que ``SKY_VALIDITY`` s ne sont pas écoulées et qu'aucune phase du compteur ne dit autre chose."""
        if not isinstance(sky, SkyRead) or sky.sky != "nuit" or sky.session_id is None or sky.captured_at is None:
            raise Uncertain("Une nuit lue dans le ciel est exigée.")
        self.sky_night = sky

    def attest_night(self, session_id, reason):
        """Retient une nuit établie par l'heure estimée (``DayClock``, intervalle dans la fenêtre de sommeil)
        pour le clic qui suit, avec les mêmes bornes que ``attest_sky`` (session, vue de jeu, ``SKY_VALIDITY`` s)."""
        self.attest_sky(SkyRead("nuit", reason, session_id, self.clock()))

    def clear_sky(self):
        self.sky_night = None

    def _sky_valid(self, session_id, screen):
        sky = self.sky_night
        if sky is None:
            return False
        if self.clock() - sky.captured_at > SKY_VALIDITY or session_id != sky.session_id:
            self.sky_night = None
            return False
        return screen == "jeu"

    def _with_sky(self, observation):
        """Phase « nuit » tirée du ciel levé, seulement quand la phase confirmée par le compteur manque."""
        reading = observation.reading
        if reading.phase is None and self._sky_valid(observation.session_id, reading.screen):
            if reading.dimension == OVERWORLD:
                return replace(observation, reading=replace(reading, phase="nuit"))
        if (reading.screen == "jeu" and reading.phase == "jour" and type(reading.day_tick) is int
                and 0 <= reading.day_tick <= WAKE_META_TICKS):
            # Réveil suivi par le lecteur de phase (séjour au lit, même lit, ciel de jour) il y a moins d'une minute :
            # preuve que ``Engine.reconcile`` d'un ``sleep`` reste sans écran du lit peut conclure (clé additive des
            # métadonnées, présente seulement dans ce cas).
            return replace(observation, metadata={**(observation.metadata or {}), "sleep_and_wake_confirmed": True})
        return observation

    def attach_day_memory(self, store):
        """Branche la mémoire du monde sur l'horloge du jeu : dernière estimation gardée à chaque lecture (écritures
        bornées) et reprise au démarrage si aucune base n'existe (``DayClock.attach``). Aucune entrée."""
        self.day_clock.attach(store)

    def day_estimate(self):
        """Heure du jeu estimée maintenant (``day_clock.DayEstimate``) ; inconnue sans base fiable. Lecture seule."""
        return self.day_clock.estimate(self.clock())

    def observation_context(self):
        """Crochet lu par ``ManagedSession.context`` : valeur de ``context.observation`` (protocole v1, additif)."""
        return self.context()

    def context(self):
        """Valeur additive de ``context.observation`` : mode, capacités offertes et retirées avec leur motif, profil,
        problèmes de la dernière lecture. Sérialisable en JSON."""
        context = observation_context(self._removals, self.names, self.require_day)
        read = self.last_read
        context["observed"] = read is not None
        # Heure du jeu estimée (E8.4, additif v1) : intervalle, phase, temps avant la nuit et l'aube ; inconnue jamais
        # devinée (``known: false`` et motif). Lecture seule, aucune entrée.
        context["day_clock"] = self.day_estimate().to_dict()
        if read is None:  # aucune lecture : aucune capacité n'est offerte (comme ``capabilities``), jamais « actions »
            context["mode"], context["available"] = "observe_only", []
        profile = self.profile
        context["profile"] = {
            "fingerprint": profile.fingerprint,
            "version": profile.version.value, "language": profile.language.value,
            "gui_scale": profile.gui_scale.value, "reasons": [str(reason) for reason in profile.reasons]}
        policy = self.config.policy
        context["menu_titles"] = {"standard": sorted(policy.standard_titles),
                                  "plugin_allowlist": sorted(policy.plugin_title_allowlist)}
        if read is not None:
            observation = read.observation
            context["session_id"] = observation.session_id
            context["interface"] = (observation.interface.value.value if observation.interface.ok else None)
            context["problems"] = [{"code": p.code, "field": p.field, "detail": p.detail}
                                   for p in observation.problems]
            context["cursor_parking"] = (list(read.parking_point)
                                         if read.needs_parking and read.parking_point is not None else None)
        if self.last_vitals is not None:
            # Barres de survie (lot A, additif v1) : dernière lecture en vue de jeu et son âge ; sous un menu, le HUD
            # est caché et cette valeur n'est jamais actuelle (l'âge le dit).
            age = max(0.0, self.clock() - self.last_vitals["captured_at"])
            context["vitals"] = {**self.last_vitals, "states": list(self.last_vitals["states"]),
                                 "age_seconds": round(age, 3)}
        icons = self.config.icons
        if hasattr(icons, "sources"):  # lecteur composite : l'identification des objets est configurée (ID2)
            context["identity"] = self._identity_context(read, tuple(icons.sources))
        return context

    def _identity_context(self, read, sources):
        """Valeur additive de ``context.observation.identity`` : sources actives et dénombrement des cases occupées du
        menu lu (identifiées, non identifiées avec leur motif, non lues). Sans coordonnée, chemin ni objet."""
        menu = read.observation.menu if read is not None else None
        identity = {"sources": list(sources), "menu": menu is not None and bool(menu.slots)}
        if identity["menu"]:
            census = slot_census(menu, read.interface.thumbnails)
            identity.update(identified=census["identified"], unidentified=census["unidentified"],
                            unidentified_by_reason=census["by_reason"], unread=census["unread"])
        return identity

    # -- interne ---------------------------------------------------------------------------------------

    def _grab_burst(self, not_before=0.0):
        self.source.guard()
        first = self.source.grab(not_before=not_before)
        if first.captured_at < not_before:
            raise Uncertain("Rafale de preuve capturée avant la fin de la stabilisation.")
        self.source.guard()
        last = self.source.grab(not_before=first.captured_at + self.burst_gap)
        return first, last

    def _read(self, not_before=0.0, *, post_place_slot=None) -> ScreenRead:
        first, last = self._grab_burst(not_before)
        self._refresh_profile(last)
        read = read_screen(self.config, self.profile, first, last, session_prefix=self._prefix(last),
                           memory=self.memory, post_place_slot=post_place_slot)
        if not 0 <= self.clock() - first.captured_at <= MAX_AGE:
            detail = "horodatage de capture hors de la fenêtre d'observation"
            unknown = Field.unknown(Quality.STALE, last.captured_at, detail, source=Source.DERIVED)
            observation = read.observation
            problems = (*read.problems, Problem("stale", "captured_at", detail))
            observation = replace(observation, world=replace(observation.world, phase=unknown, day_tick=unknown),
                                  problems=problems)
            read = replace(read, observation=observation, memory=replace(read.memory, phase=PhaseMemory()),
                           problems=problems)
        self.memory = read.memory
        self.adopted_at = None
        self.last_burst = (first, last)  # lecture aboutie seulement : ``observe_since`` la date par cette rafale
        return read

    def _break_phase_continuity(self):
        self.memory = replace(self.memory, phase=PhaseMemory())
        self.last_read = None
        self.sky_night = None  # une lecture ratée ou une garde refusée abandonne la nuit lue dans le ciel
        self._removals = ()

    def clear_menu_memory(self):
        """Invalide l'ancre utilisée pour relier un menu à une vue de jeu antérieure."""
        self.memory = replace(self.memory, menu=None, world=None, hands=None)

    def _prefix(self, frame: CapturedFrame):
        if self.session_prefix is not None:
            return self.session_prefix
        return f"scr-{frame.window.pid}-{frame.window.hwnd}-{self.launch}"

    def _refresh_profile(self, frame):
        if self.profile.resolution != frame.window.size and self.profile_factory is not None:
            self.profile = self.profile_factory(frame.window.size)

    def _publish(self, read):
        self.last_read = read
        removals = capability_mask(read.observation, self.profile, self.names, self.require_day,
                                   self._thumbnails(read))
        observation = read.observation
        world_view = observation.interface.ok and observation.interface.value is Interface.WORLD
        if not world_view:
            self.last_menu_seq = observation.seq
        if (world_view and observation.world.vitals is not None
                and not any(problem.code in BLOCKING_PROBLEMS for problem in observation.problems)):
            vitals = vitals_dict(observation.world.vitals)
            if vitals is not None:
                self.last_vitals = vitals
        if world_view and self._sky_valid(observation.session_id, "jeu"):
            # Nuit lue dans le ciel levé : seule la phase (et le compteur qui la recoupe) manque à ``sleep``.
            removals = tuple(removal for removal in removals
                             if removal.name != "sleep" or not set(removal.missing) <= {"phase", "day_tick"})
        self._removals = removals

    def identification_active(self):
        """Vrai si l'identification par gabarits (S1) est active : seul cas où une pile non identifiée reste une case
        lue (lot ID3). Sinon (lecteur nul, d'empreintes seul), comportement antérieur : tout objet inconnu retire
        ``transfer_exact`` du masque et rend le groupe inconnu pour le moteur."""
        return "templates" in getattr(self.config.icons, "sources", ())

    def _thumbnails(self, read):
        return read.interface.thumbnails if self.identification_active() else None


__all__ = ["DEFAULT_BURST_GAP", "DEFAULT_PARK_SETTLE", "SKY_VALIDITY", "ScreenAdapter", "SkyRead"]
