"""Branchement réel du backend d'observation par écran (lot L7, sections 2.1 et 3 de docs/observation-ecran.md).

Seule couche qui assemble les morceaux de plateforme : source de trames Win32 (``runtime.screen_source``), profil du
client lu en lecture seule (``runtime.client_files``), police construite depuis une feuille de glyphes du client et
calibration d'icônes locale (``runtime.icon_store``). Tout est **injectable** : un test fournit une source
simulée, un profil et un lecteur d'icônes sans fenêtre ni fichier ; ``build_screen_observer`` ne code en dur ni
chemin, ni titre de fenêtre, ni version.

Aucune entrée clavier ou souris n'est émise ici : ``parker`` (déplacement du curseur vers le point de stationnement)
est un rappel que l'appelant fournit, par le circuit de validation des entrées (E6), ou omet.
"""

import dataclasses
import os
from functools import partial

from runtime.client_files import (
    FONT_MEMBER,
    LANG_MEMBER,
    decode_png,
    detect_client_paths,
    load_client_profile,
    open_resource_stack,
    read_configured_lang,
    read_lang,
    read_lang_from_assets,
    read_mod_names,
    read_png,
    resolve_client_version,
    resource_stack_signature,
)
from runtime.icon_store import calibration_path, load_calibration, save_calibration
from runtime.identity_store import cache_key, cache_path, is_inside, load_templates, save_templates
from runtime.screen_source import DesktopApi, Win32FrameSource

from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_gauges import build_gauges
from minecraftia.screen_icons import (
    FingerprintIconReader,
    IconCalibration,
    IconGeometry,
    ItemNames,
    item_names_from_lang,
)
from minecraftia.screen_identity import CompositeIconReader, identity_key
from minecraftia.screen_observation import Problem
from minecraftia.screen_policy import ScreenPolicy, policy_from_language
from minecraftia.screen_reader import HudStyle, ReaderConfig
from minecraftia.screen_templates import build_silhouettes, build_templates, items_from_model_paths
from minecraftia.screen_text import font_from_glyph_sheet
from minecraftia.screen_vitals import build_vitals, hotbar_texture
from minecraftia.state import IdentityConfig, ScreenConfig, Uncertain


class ScreenObserver(ScreenAdapter):
    """``ScreenAdapter`` branché sur les fichiers du client : recharge le profil quand la fenêtre change de taille
    et refait le lecteur d'icônes de la calibration propre au nouveau profil.

    ``startup_problems`` : ``Problem`` de la calibration au démarrage (fichier absent = normal, illisible ou d'un
    autre profil = rejeté et signalé) ; ils figurent dans ``context``.

    ``policy_factory`` : ``profil -> (politique, problèmes)``, qui dérive les titres standard de la langue du client
    (``policy_from_language``) ; rappelée quand la langue du profil change. ``resource_problems`` : ses problèmes
    (langue illisible => titres de repli), publiés dans ``context["resources"]``."""

    def __init__(self, *args, calibration_dir=None, startup_problems=(), policy_factory=None, resource_problems=(),
                 identity=None, identity_problems=(), identity_config=None, names_loader=None,
                 detection_problems=(), mod_names_loader=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.identity_config = identity_config if identity_config is not None else IdentityConfig()
        self.names_loader = names_loader  # ``langue -> mapping`` du fichier de langue du client, en lecture seule
        self._names = {}
        self.mod_names_loader = mod_names_loader  # ``langue -> ModNames | None`` (jars de ``mods/``, lecture seule)
        self.mod_problems = ()
        self.mod_status = None
        self.calibration_dir = calibration_dir
        self.startup_problems = tuple(startup_problems)
        self.policy_factory = policy_factory
        self.resource_problems = tuple(resource_problems)
        self.identity = identity
        self.identity_problems = tuple(identity_problems)
        self.detection_problems = tuple(detection_problems)  # chemins du client non détectés (lot ID5), sans chemin

    def _refresh_profile(self, frame):
        before = self.profile
        super()._refresh_profile(frame)
        if self.profile is not before and (self.calibration_dir is not None or self.identity is not None):
            icons, problems = (load_icon_reader(self.calibration_dir, self.profile)
                               if self.calibration_dir is not None else (None, ()))
            if self.identity is not None:
                icons, self.identity_problems = self.identity.compose(self.profile, icons)
            self.config = dataclasses.replace(self.config, icons=icons)
            self.startup_problems = problems
        if (self.profile is not before and self.policy_factory is not None
                and self.profile.language != before.language):
            policy, self.resource_problems = self.policy_factory(self.profile)
            self.config = dataclasses.replace(self.config, policy=policy)

    def _publish(self, read):
        super()._publish(read)
        self._learn_drawings(read)

    def _learn_drawings(self, read):
        """Enregistre dans la calibration le dessin des objets identifiés valablement dans un menu (``read.drawings``),
        pour la lecture de la barre en vue de jeu. N'écrit que si un dessin est nouveau ; sans dossier de calibration
        ou en cas d'échec d'écriture, la lecture continue sans apprendre (jamais d'effet sur l'observation)."""
        icons = self.config.icons
        if not read.drawings or self.calibration_dir is None or not hasattr(icons, "with_drawings"):
            return
        try:
            calibration = icons.with_drawings(read.drawings)
            if calibration is not None:
                self.adopt_calibration(calibration)
        except Uncertain:
            return

    def item_names(self):
        """``ItemNames`` (nom affiché -> identifiants) de la langue du profil courant, lus en lecture seule dans le
        fichier de langue du client (lot ID4 : confirmation et apprentissage par l'infobulle). Mémorisés par langue.
        ``Uncertain`` si aucune source de langue n'est configurée ou si elle est illisible."""
        if self.names_loader is None:
            raise Uncertain("aucun fichier de langue configuré : les noms d'infobulle ne peuvent pas être comparés")
        language = self.profile.language.value if self.profile.language.ok else None
        if language not in self._names:
            mapping = self.names_loader(language)
            if not mapping:
                raise Uncertain("fichier de langue vide ou absent : les noms d'infobulle ne peuvent pas être comparés")
            names = item_names_from_lang(mapping)
            if self.mod_names_loader is not None:
                names = self._with_mod_names(names, language)
            self._names[language] = names
        return self._names[language]

    def _with_mod_names(self, names, language):
        """``names`` complétée par les noms des mods installés. Un nom porté par plusieurs identifiants (vanilla et
        mod, ou deux mods) reste ambigu : la table rend alors tous les identifiants. Jamais d'échec : un mod illisible
        est ignoré et signalé (``context["mod_names"]``)."""
        try:
            found = self.mod_names_loader(language)
        except Uncertain as error:
            self.mod_problems = (Problem("unreadable", "mods.names", str(error)),)
            return names
        if found is None:
            return names
        self.mod_problems, self.mod_status = found.problems, found.status
        merged = {name: set(ids) for name, ids in names.by_name.items()}
        for table in found.tables:
            for name, ids in item_names_from_lang(table).by_name.items():
                merged.setdefault(name, set()).update(ids)
        return ItemNames({name: tuple(sorted(ids)) for name, ids in merged.items()})

    def adopt_calibration(self, calibration):
        """Persiste ``calibration`` (empreintes apprises par survol, lot ID4) dans le dossier de calibration hors Git
        puis remplace le lecteur d'icônes courant par un lecteur de même composition qui la porte. Écriture atomique
        (``icon_store``) ; si elle échoue, rien ne change (``Uncertain``). Sans dossier de calibration ou sans lecteur
        d'empreintes, l'apprentissage est refusé : une empreinte non persistée serait perdue au prochain démarrage."""
        icons = self.config.icons
        if self.calibration_dir is None or icons is None or not hasattr(icons, "with_calibration"):
            raise Uncertain("apprentissage impossible : aucun dossier de calibration ou lecteur d'empreintes")
        adopted = icons.with_calibration(calibration)  # vérifie la compatibilité (profil, échelle, géométrie)
        try:
            save_calibration(calibration_path(self.calibration_dir, calibration), calibration)
        except OSError as error:
            raise Uncertain(f"calibration non écrite : {type(error).__name__}") from error
        self.config = dataclasses.replace(self.config, icons=adopted)

    @property
    def titles_source(self):
        """``explicit`` (politique fournie), ``language`` (fichier de langue du client) ou ``fallback``."""
        if self.policy_factory is None:
            return "explicit"
        return "fallback" if any(p.field == "policy.standard_titles" for p in self.resource_problems) else "language"

    def context(self):
        context = super().context()
        context["calibration"] = [{"code": p.code, "field": p.field, "detail": p.detail}
                                  for p in self.startup_problems]
        context["resources"] = [{"code": p.code, "field": p.field, "detail": p.detail}
                                for p in (*self.resource_problems, *self.identity_problems)]
        if self.detection_problems:  # clé additive : absente tant que tout est configuré ou détecté
            context["client_paths"] = [{"code": p.code, "field": p.field, "detail": p.detail}
                                      for p in self.detection_problems]
        if self.mod_status is not None or self.mod_problems:  # additif : absent sans dossier mods (vanilla)
            context["mod_names"] = {**(self.mod_status or {}), "problems": [
                {"code": p.code, "field": p.field, "detail": p.detail} for p in self.mod_problems]}
        if self.identity is not None:
            context["identity_sources"] = dict(self.identity.status)
        context["menu_titles"]["source"] = self.titles_source
        return context


def load_icon_reader(calibration_dir, profile):
    """``(lecteur, problèmes)`` : ``FingerprintIconReader`` de la calibration locale du profil, ou ``None`` si le
    profil ne permet aucune calibration (échelle ou packs inconnus) ; une calibration d'un autre profil est rejetée."""
    try:
        geometry = IconGeometry(scale=profile.gui_scale.value if profile.gui_scale.ok else 0)
        empty = IconCalibration.empty(profile, geometry)
    except Uncertain as error:
        return None, (Problem("masked", "icons.calibration", str(error)),)
    calibration, problems = load_calibration(calibration_path(calibration_dir, empty), profile, geometry)
    return FingerprintIconReader(geometry, calibration, profile=profile), problems


class IdentitySources:
    """Gabarits d'identification (S1) construits depuis les ressources du client, en lecture seule (lot ID2).

    ``compose(profil, appris)`` rend ``(lecteur d'icônes, problèmes)`` : un ``CompositeIconReader`` S4 -> S1 -> inconnu
    quand les gabarits sont disponibles, sinon le lecteur ``appris`` inchangé (avec le motif en ``Problem``). Les
    gabarits sont mémorisés pour la session et mis en cache sous ``cache_dir`` (``reports/screen``) ; la clé du cache
    mêle l'empreinte des sources et l'identité du client (version, chargeur, packs, échelle). Rien n'est écrit dans
    l'instance ni dans une source : un ``cache_dir`` situé dans l'un des ``protected_dirs`` ou dans un dossier de
    pack est refusé (pas de cache sur disque, ``Problem``).

    ``client_jar`` et ``resource_sources`` : voir ``state.ScreenConfig`` (priorité décroissante, jar en dernier).
    """

    def __init__(self, client_jar=None, resource_sources=(), *, config=None, cache_dir=None, protected_dirs=()):
        self.client_jar = client_jar
        self.resource_sources = tuple(resource_sources or ())
        if client_jar is None and not self.resource_sources:
            raise Uncertain("Identification : fournir client_jar ou resource_sources.")
        self.config = config if config is not None else IdentityConfig()
        if not isinstance(self.config, IdentityConfig):
            raise Uncertain("Identification : configuration invalide.")
        self.cache_dir, self._notes = cache_dir, ()
        sources = [str(p) for p in (*self.resource_sources, *([client_jar] if client_jar is not None else []))]
        forbidden = [*[p for p in protected_dirs if p is not None], *[p for p in sources if os.path.isdir(p)]]
        if cache_dir is not None and any(is_inside(cache_dir, folder) for folder in forbidden):
            self.cache_dir = None
            self._notes = (Problem("inconsistent", "identity.cache", "dossier de cache dans l'instance ou une source "
                                   "de ressources : aucun cache sur disque"),)
        self._memo, self._silhouette_memo, self._gauge_memo = {}, {}, {}
        self.status = {"mode": self.config.mode, "active": False, "templates": 0, "skipped": 0, "cache": "none"}

    def compose(self, profile, learned):
        problems = list(self._notes)
        self.status = {"mode": self.config.mode, "active": False, "templates": 0, "skipped": 0, "cache": "none"}
        if not self.config.templates_enabled:
            return learned, ()
        try:
            geometry = IconGeometry(scale=profile.gui_scale.value if profile.gui_scale.ok else 0)
        except Uncertain:
            problems.append(Problem("masked", "identity.templates",
                                    "échelle d'interface inconnue : gabarits désactivés"))
            return learned, tuple(problems)
        templates, found = self._templates(profile)
        problems.extend(found)
        if templates is None:
            return learned, tuple(problems)
        self.status.update(templates=len(templates), skipped=len(templates.skipped))
        if not len(templates):
            problems.append(Problem("masked", "identity.templates", "aucun objet plat couvert par ces ressources"))
            return learned, tuple(problems)
        unlisted = [p for p in (profile.resource_packs.value if profile.resource_packs.ok else ())
                    if isinstance(p, str) and p.startswith("file/")]
        if unlisted and not self.resource_sources:
            problems.append(Problem("inconsistent", "identity.packs", f"{len(unlisted)} pack(s) de ressources actif(s) "
                                    "sans resource_sources : les objets qu'ils redessinent resteront inconnus"))
        silhouettes = self._silhouettes(profile)
        gauges = self._gauges(profile)
        try:
            reader = CompositeIconReader(geometry, learned=learned, templates=templates,
                                         tolerance=self.config.tolerance, silhouettes=silhouettes, gauges=gauges)
        except Uncertain as error:
            problems.append(Problem("inconsistent", "identity.templates", str(error)))
            return learned, tuple(problems)
        self.status["active"] = True
        return reader, tuple(problems)

    def _silhouettes(self, profile):
        """Silhouettes des cases d'armure et de seconde main vides, lues dans les mêmes ressources (lecture seule) ;
        ``None`` si elles sont indisponibles : ces cases restent alors illisibles (comportement d'avant). Aucun
        ``Problem`` ni champ de statut n'est ajouté : le contexte public ne change pas."""
        try:
            signature = resource_stack_signature(self.client_jar, self.resource_sources)
        except Uncertain:
            return None
        key = cache_key(signature, identity_key(profile))
        if key in self._silhouette_memo:
            return self._silhouette_memo[key]
        stack, _ = open_resource_stack(self.client_jar, self.resource_sources)
        if stack is None:
            return None
        try:
            with stack:
                found = build_silhouettes(stack.read, decode_png)
        except Uncertain:
            return None
        self._silhouette_memo[key] = found if len(found) else None
        return self._silhouette_memo[key]

    def _gauges(self, profile):
        """Sprites de la flèche et de la flamme du four (E8.3), lus dans les mêmes ressources (lecture seule) ; ``None``
        s'ils sont indisponibles : la flèche reste alors lue comme avant (illisible sur un vrai écran) et la flamme
        n'est pas lue. Aucun ``Problem`` ni champ de statut n'est ajouté : le contexte public ne change pas."""
        try:
            signature = resource_stack_signature(self.client_jar, self.resource_sources)
        except Uncertain:
            return None
        key = cache_key(signature, identity_key(profile))
        if key in self._gauge_memo:
            return self._gauge_memo[key]
        stack, _ = open_resource_stack(self.client_jar, self.resource_sources)
        if stack is None:
            return None
        try:
            with stack:
                found = build_gauges(stack.read, decode_png)
        except Uncertain:
            return None
        self._gauge_memo[key] = found if len(found) else None
        return self._gauge_memo[key]

    def _templates(self, profile):
        try:
            signature = resource_stack_signature(self.client_jar, self.resource_sources)
        except Uncertain as error:
            return None, (Problem("unreadable", "identity.sources", str(error)),)
        key = cache_key(signature, identity_key(profile))
        if key in self._memo:
            templates, problems = self._memo[key]
            self.status["cache"] = "memory"
            return templates, problems
        problems, templates = [], None
        if self.cache_dir is not None:
            templates, found = load_templates(cache_path(self.cache_dir, key), key)
            problems.extend(found)  # cache illisible ou périmé : signalé, puis reconstruit
            if templates is not None:
                self.status["cache"] = "hit"
        if templates is None:
            stack, found = open_resource_stack(self.client_jar, self.resource_sources)
            if stack is None:
                return None, (*problems, *found)
            try:
                with stack:
                    templates = build_templates(stack.read, items_from_model_paths(stack.paths()), decode_png)
                    faults = stack.errors + stack.refused
            except Uncertain as error:
                return None, (*problems, Problem("unreadable", "identity.sources", str(error)))
            self.status["cache"] = "built"
            if faults:
                problems.append(Problem("unreadable", "identity.sources",
                                        f"{faults} lecture(s) de ressource refusée(s) ou en erreur : les objets "
                                        "concernés ne sont pas couverts (cache non écrit)"))
            elif self.cache_dir is not None:
                try:
                    save_templates(cache_path(self.cache_dir, key), key, templates)
                except (OSError, ValueError) as error:
                    problems.append(Problem("unreadable", "identity.cache", type(error).__name__))
        self._memo[key] = (templates, tuple(problems))
        return templates, tuple(problems)


def build_screen_observer(hwnd=None, *, screen=None, source=None, api=None, instance_dir=None, profile=None,
                          resolution=None, version=None, loader=None, layout=None, font=None, font_path=None,
                          font_member=None, icons=None, calibration_dir=None, policy=None, plugin_titles=None,
                          lang=None, lang_loader=None, reader_options=None, client_jar=None, resource_sources=None,
                          identity=None, detect_paths=True, mod_names=True, **adapter_options):
    """``ScreenObserver`` prêt pour ``Engine``. Chaque morceau se fournit déjà construit ou se construit :

    - ``source`` (``FrameSource``) ou ``api`` + ``hwnd`` (``Win32FrameSource``) ; sans eux, ``DesktopApi`` réel ;
    - ``profile`` ou ``instance_dir`` (+ ``resolution``, ``version``, ``loader``, ``layout``) : profil lu en
      lecture seule, recalculé si la fenêtre change de taille ;
    - ``font`` (``GlyphFont``) ou ``font_path`` (+ ``font_member`` d'une archive) : feuille ``ascii.png`` du client ;
    - ``icons`` (``IconReader``) ou ``calibration_dir`` : calibration locale propre au profil ;
    - ``screen`` (``state.ScreenConfig``, clé ``screen`` de la configuration) : valeurs par défaut de ``instance_dir``,
      ``version``, ``loader``, ``font_path``, ``font_member``, ``plugin_titles`` et de la source de langue ; un
      argument explicite l'emporte ;
    - ``client_jar``, ``resource_sources``, ``identity`` (``IdentitySources`` déjà construit) : identification des
      objets par gabarits calculés depuis les ressources du client (lot ID2), lues en lecture seule. Sans
      ``client_jar`` ni ``resource_sources`` (ni dans ``screen``), le lecteur d'icônes est celui de la calibration,
      inchangé ; avec ``icons`` explicite, aucun gabarit n'est ajouté. Les mêmes ressources fournissent les sprites
      des barres de survie (``load_vitals``, ``ReaderConfig.vitals``) sauf si ``reader_options`` donne ``vitals`` ;
    - chemins du client absents (lot ID5) : ``font_path``, ``client_jar`` et la source de langue qui manquent sont
      détectés en lecture seule depuis ``instance_dir`` et les dossiers du lanceur parents
      (``runtime.client_files.detect_client_paths`` ; jamais la ligne de commande du processus). Une valeur explicite
      l'emporte toujours ; ``detect_paths=False`` désactive la détection. Un échec (aucun candidat, plusieurs
      candidats différents, version inconnue) est un ``Problem`` ``client.*`` dans ``context["client_paths"]`` (sans
      chemin), et une erreur explicite seulement si la police manque ;
    - ``mod_names`` (vrai par défaut) : avec ``instance_dir``, les noms d'objets des mods du dossier ``mods/`` du jeu
      complètent la table nom -> identifiants de l'infobulle (``read_mod_names``, lecture seule des fichiers de langue
      de la langue active) ; ``False`` coupe cette lecture. Ignoré si ``lang`` ou ``lang_loader`` est fourni
      (table explicite, utilisée seule). Sans dossier ``mods/``, rien ne change ;
    - ``policy`` : doit exiger la relecture curseur garé (``ScreenPolicy.strict()``, valeur par défaut). Fournie, elle
      est utilisée telle quelle ; sinon les titres standard de coffre viennent du fichier de langue du client
      (``lang`` : mapping déjà lu, ou ``lang_loader(langue)`` : lecteur ; sans eux, ``screen.lang_path`` ou
      ``screen.assets_dir``), avec ``plugin_titles`` comme liste blanche (Q10). Langue illisible : titres de repli
      et ``Problem`` dans ``context["resources"]`` ;
    - ``reader_options`` : champs de ``ReaderConfig`` (formats F3, styles, ``max_speed``…). En usage normal la
      phase est recoupée dans la mémoire de cet observateur, vide lors d'un nouvel appel à ``observe`` en CLI ;
    - ``adapter_options`` : ``parker``, ``auto_park``, ``burst_gap``, ``clock``, ``sleep``, ``session_prefix``,
      ``names``.
    """
    identity_config = None
    explicit_lang = lang is not None or lang_loader is not None
    if screen is not None:
        if not isinstance(screen, ScreenConfig):
            raise Uncertain("La configuration d'écran doit être un ScreenConfig.")
        instance_dir = screen.instance_dir if instance_dir is None else instance_dir
        version = screen.version if version is None else version
        loader = screen.loader if loader is None else loader
        font_path = screen.font_path if font_path is None else font_path
        font_member = screen.font_member if font_member is None else font_member
        plugin_titles = screen.plugin_titles if plugin_titles is None else plugin_titles
        client_jar = screen.client_jar if client_jar is None else client_jar
        resource_sources = screen.resource_sources if resource_sources is None else resource_sources
        identity_config = screen.identity
        if lang is None and lang_loader is None and (screen.lang_path or screen.assets_dir):
            lang_loader = partial(_configured_lang, screen)
    if policy is not None and (not isinstance(policy, ScreenPolicy) or not policy.require_parked_recheck):
        raise Uncertain("Le backend écran exige ScreenPolicy.strict() : relecture garée avant tout clic de case.")
    detection_problems = ()
    if detect_paths and instance_dir is not None and version is None:
        try:  # version non déclarée : celle des métadonnées d'instance, sinon le profil reste sans version (signalé)
            version = resolve_client_version(instance_dir)
        except Uncertain:
            pass
    if detect_paths and instance_dir is not None:
        want_font = font is None and font_path is None and font_member is None
        want_identity = (client_jar is None and icons is None and identity is None
                         and (identity_config is None or identity_config.templates_enabled))
        want_lang = not explicit_lang and not (screen is not None and (screen.lang_path or screen.assets_dir))
        if want_font or want_identity or want_lang:
            detected = detect_client_paths(instance_dir, version, want_jar=client_jar is None,
                                           want_assets=want_lang)
            detection_problems = detected.problems
            jar = client_jar if client_jar is not None else detected.client_jar
            if want_font and jar is not None:
                font_path, font_member = str(jar), FONT_MEMBER
            if want_identity and jar is not None:
                client_jar = str(jar)
            if want_lang and (detected.assets_dir is not None or jar is not None):
                lang_loader = partial(_detected_lang, dataclasses.replace(detected, client_jar=jar))
    if source is None:
        if type(hwnd) is not int or hwnd <= 0:
            raise Uncertain("Indiquer le HWND de la fenêtre du jeu (ou fournir une source de trames).")
        if api is None:
            from runtime.minecraft_control import Windows  # import tardif : Windows seulement

            api = DesktopApi(Windows())
        timing = {name: adapter_options[name] for name in ("clock", "sleep") if name in adapter_options}
        source = Win32FrameSource(api, hwnd, **timing)
    if font is None:
        if font_path is None:
            raise Uncertain("Fournir la police du client (feuille de glyphes) ou une GlyphFont."
                            + "".join(f" Détection : {p.detail}" for p in detection_problems))
        font = font_from_glyph_sheet(read_png(font_path, font_member))

    profile_factory = None
    if instance_dir is not None:
        def profile_factory(size):
            return load_client_profile(instance_dir, tuple(size), version=version, loader=loader, layout=layout)
    if profile is None:
        if profile_factory is None:
            raise Uncertain("Fournir un profil client ou le dossier d'instance (lecture seule d'options.txt).")
        size = resolution or _source_size(source)
        profile = profile_factory(size)

    problems, identity_problems = (), ()
    if icons is None:
        if identity is None and (client_jar is not None or resource_sources) and (
                identity_config is None or identity_config.templates_enabled):
            identity = IdentitySources(client_jar, resource_sources or (), config=identity_config,
                                       cache_dir=calibration_dir, protected_dirs=(instance_dir,))
        if calibration_dir is not None:
            icons, problems = load_icon_reader(calibration_dir, profile)
        if identity is not None:
            icons, identity_problems = identity.compose(profile, icons)
    else:
        identity = None  # un lecteur d'icônes explicite l'emporte : aucun gabarit n'y est ajouté
    policy_factory, resource_problems = None, ()
    if policy is None:
        policy_factory = _policy_factory(lang, lang_loader, tuple(plugin_titles or ()))
        policy, resource_problems = policy_factory(profile)
    options = dict(reader_options or {})
    if "vitals" not in options and (client_jar is not None or resource_sources):
        vitals = load_vitals(client_jar, resource_sources or ())
        if vitals is not None:
            options["vitals"] = vitals
    if "hud" not in options and (client_jar is not None or resource_sources):
        options["hud"] = load_hud_style(client_jar, resource_sources or ())
    config = ReaderConfig(font=font, icons=icons, policy=policy, **options)
    names_loader = None
    if lang is not None:
        names_loader = lambda _language: lang  # noqa: E731 - mapping déjà lu, quelle que soit la langue
    elif lang_loader is not None:
        names_loader = lang_loader
    mod_names_loader = None
    if mod_names and instance_dir is not None and not explicit_lang:
        mod_names_loader = partial(read_mod_names, instance_dir)
    if identity is not None:
        identity_config = identity.config
    return ScreenObserver(source, profile, config, profile_factory=profile_factory, calibration_dir=calibration_dir,
                          startup_problems=problems, policy_factory=policy_factory,
                          resource_problems=resource_problems, identity=identity, detection_problems=detection_problems,
                          identity_problems=identity_problems, identity_config=identity_config,
                          names_loader=names_loader, mod_names_loader=mod_names_loader, **adapter_options)


def load_vitals(client_jar, resource_sources=()):
    """Sprites des barres de survie (santé, faim, air, armure ; lot A de docs/monde-survie.md) lus dans les ressources
    du client en lecture seule, comme les jauges du four ; ``None`` s'ils sont indisponibles : la lecture est alors
    absente et le comportement est celui d'avant. Aucun ``Problem`` n'est ajouté au contexte public."""
    try:
        stack, _ = open_resource_stack(client_jar, resource_sources)
    except (Uncertain, OSError, ValueError):
        return None
    if stack is None:
        return None
    try:
        with stack:
            found = build_vitals(stack.read, decode_png)
    except (Uncertain, OSError, ValueError):
        return None
    return found if len(found) else None


def load_hud_style(client_jar, resource_sources=()):
    """``HudStyle`` avec la texture de la barre d'objets du client, lue comme ``load_vitals`` ; sans elle, style par
    défaut et lecture d'avant."""
    try:
        stack, _ = open_resource_stack(client_jar, resource_sources)
        if stack is None:
            return HudStyle()
        with stack:
            return HudStyle(texture=hotbar_texture(stack.read, decode_png))
    except (Uncertain, OSError, ValueError):
        return HudStyle()


def _configured_lang(screen, language):
    return read_configured_lang(language, lang_path=screen.lang_path, lang_member=screen.lang_member,
                                assets_dir=screen.assets_dir, assets_index=screen.assets_index)


def _detected_lang(detected, language):
    """Fichier de langue depuis les chemins détectés : ``en_us`` est dans le jar du client, les autres langues passent
    par l'index d'actifs du lanceur. Lecture seule ; ``Uncertain`` si la source détectée ne le fournit pas."""
    if language == "en_us" and detected.client_jar is not None:
        return read_lang(detected.client_jar, LANG_MEMBER.format(language=language))
    if detected.assets_dir is None:
        raise Uncertain("Aucun dossier d'actifs détecté pour cette langue.")
    return read_lang_from_assets(detected.assets_dir, language, detected.assets_index)


def _policy_factory(lang, lang_loader, plugin_titles):
    """``profil -> (politique, problèmes)`` : titres standard de la langue du profil, liste blanche de plugins."""
    def make(profile):
        mapping, problems = lang, ()
        if mapping is None and lang_loader is not None:
            try:
                mapping = lang_loader(profile.language.value if profile.language.ok else None)
            except Uncertain as error:
                problems = (Problem("unreadable", "language", str(error)),)
        policy, found = policy_from_language(mapping, plugin_titles=plugin_titles)
        return policy, problems + found
    return make


def _source_size(source):
    """Taille cliente de la fenêtre de référence d'une source Win32 ; ``Uncertain`` si la source ne la donne pas."""
    reference = getattr(source, "reference", None)
    if reference is None:
        raise Uncertain("Indiquer la résolution (``resolution``) : la source de trames ne la fournit pas.")
    return tuple(reference.size)
