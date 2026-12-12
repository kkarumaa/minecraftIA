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
from functools import partial

from runtime.client_files import load_client_profile, read_configured_lang, read_png
from runtime.icon_store import calibration_path, load_calibration
from runtime.screen_source import DesktopApi, Win32FrameSource

from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry
from minecraftia.screen_observation import Problem
from minecraftia.screen_policy import ScreenPolicy, policy_from_language
from minecraftia.screen_reader import ReaderConfig
from minecraftia.screen_text import font_from_glyph_sheet
from minecraftia.state import ScreenConfig, Uncertain


class ScreenObserver(ScreenAdapter):
    """``ScreenAdapter`` branché sur les fichiers du client : recharge le profil quand la fenêtre change de taille
    et refait le lecteur d'icônes de la calibration propre au nouveau profil.

    ``startup_problems`` : ``Problem`` de la calibration au démarrage (fichier absent = normal, illisible ou d'un
    autre profil = rejeté et signalé) ; ils figurent dans ``context``.

    ``policy_factory`` : ``profil -> (politique, problèmes)``, qui dérive les titres standard de la langue du client
    (``policy_from_language``) ; rappelée quand la langue du profil change. ``resource_problems`` : ses problèmes
    (langue illisible => titres de repli), publiés dans ``context["resources"]``."""

    def __init__(self, *args, calibration_dir=None, startup_problems=(), policy_factory=None, resource_problems=(),
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.calibration_dir = calibration_dir
        self.startup_problems = tuple(startup_problems)
        self.policy_factory = policy_factory
        self.resource_problems = tuple(resource_problems)

    def _refresh_profile(self, frame):
        before = self.profile
        super()._refresh_profile(frame)
        if self.profile is not before and self.calibration_dir is not None:
            icons, problems = load_icon_reader(self.calibration_dir, self.profile)
            self.config = dataclasses.replace(self.config, icons=icons)
            self.startup_problems = problems
        if (self.profile is not before and self.policy_factory is not None
                and self.profile.language != before.language):
            policy, self.resource_problems = self.policy_factory(self.profile)
            self.config = dataclasses.replace(self.config, policy=policy)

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
                                for p in self.resource_problems]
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


def build_screen_observer(hwnd=None, *, screen=None, source=None, api=None, instance_dir=None, profile=None,
                          resolution=None, version=None, loader=None, layout=None, font=None, font_path=None,
                          font_member=None, icons=None, calibration_dir=None, policy=None, plugin_titles=None,
                          lang=None, lang_loader=None, reader_options=None, **adapter_options):
    """``ScreenObserver`` prêt pour ``Engine``. Chaque morceau se fournit déjà construit ou se construit :

    - ``source`` (``FrameSource``) ou ``api`` + ``hwnd`` (``Win32FrameSource``) ; sans eux, ``DesktopApi`` réel ;
    - ``profile`` ou ``instance_dir`` (+ ``resolution``, ``version``, ``loader``, ``layout``) : profil lu en
      lecture seule, recalculé si la fenêtre change de taille ;
    - ``font`` (``GlyphFont``) ou ``font_path`` (+ ``font_member`` d'une archive) : feuille ``ascii.png`` du client ;
    - ``icons`` (``IconReader``) ou ``calibration_dir`` : calibration locale propre au profil ;
    - ``screen`` (``state.ScreenConfig``, clé ``screen`` de la configuration) : valeurs par défaut de ``instance_dir``,
      ``version``, ``loader``, ``font_path``, ``font_member``, ``plugin_titles`` et de la source de langue ; un
      argument explicite l'emporte ;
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
    if screen is not None:
        if not isinstance(screen, ScreenConfig):
            raise Uncertain("La configuration d'écran doit être un ScreenConfig.")
        instance_dir = screen.instance_dir if instance_dir is None else instance_dir
        version = screen.version if version is None else version
        loader = screen.loader if loader is None else loader
        font_path = screen.font_path if font_path is None else font_path
        font_member = screen.font_member if font_member is None else font_member
        plugin_titles = screen.plugin_titles if plugin_titles is None else plugin_titles
        if lang is None and lang_loader is None and (screen.lang_path or screen.assets_dir):
            lang_loader = partial(_configured_lang, screen)
    if policy is not None and (not isinstance(policy, ScreenPolicy) or not policy.require_parked_recheck):
        raise Uncertain("Le backend écran exige ScreenPolicy.strict() : relecture garée avant tout clic de case.")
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
            raise Uncertain("Fournir la police du client (feuille de glyphes) ou une GlyphFont.")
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

    problems = ()
    if icons is None and calibration_dir is not None:
        icons, problems = load_icon_reader(calibration_dir, profile)
    policy_factory, resource_problems = None, ()
    if policy is None:
        policy_factory = _policy_factory(lang, lang_loader, tuple(plugin_titles or ()))
        policy, resource_problems = policy_factory(profile)
    config = ReaderConfig(font=font, icons=icons, policy=policy, **(reader_options or {}))
    return ScreenObserver(source, profile, config, profile_factory=profile_factory, calibration_dir=calibration_dir,
                          startup_problems=problems, policy_factory=policy_factory,
                          resource_problems=resource_problems, **adapter_options)


def _configured_lang(screen, language):
    return read_configured_lang(language, lang_path=screen.lang_path, lang_member=screen.lang_member,
                                assets_dir=screen.assets_dir, assets_index=screen.assets_index)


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
