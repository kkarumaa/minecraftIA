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

from runtime.client_files import load_client_profile, read_png
from runtime.icon_store import calibration_path, load_calibration
from runtime.screen_source import DesktopApi, Win32FrameSource

from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry
from minecraftia.screen_observation import Problem
from minecraftia.screen_policy import ScreenPolicy
from minecraftia.screen_reader import ReaderConfig
from minecraftia.screen_text import font_from_glyph_sheet
from minecraftia.state import Uncertain


class ScreenObserver(ScreenAdapter):
    """``ScreenAdapter`` branché sur les fichiers du client : recharge le profil quand la fenêtre change de taille
    et refait le lecteur d'icônes de la calibration propre au nouveau profil.

    ``startup_problems`` : ``Problem`` de la calibration au démarrage (fichier absent = normal, illisible ou d'un
    autre profil = rejeté et signalé) ; ils figurent dans ``context``."""

    def __init__(self, *args, calibration_dir=None, startup_problems=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.calibration_dir = calibration_dir
        self.startup_problems = tuple(startup_problems)

    def _refresh_profile(self, frame):
        before = self.profile
        super()._refresh_profile(frame)
        if self.profile is not before and self.calibration_dir is not None:
            icons, problems = load_icon_reader(self.calibration_dir, self.profile)
            self.config = dataclasses.replace(self.config, icons=icons)
            self.startup_problems = problems

    def context(self):
        context = super().context()
        context["calibration"] = [{"code": p.code, "field": p.field, "detail": p.detail}
                                  for p in self.startup_problems]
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


def build_screen_observer(hwnd=None, *, source=None, api=None, instance_dir=None, profile=None, resolution=None,
                          version=None, loader=None, layout=None, font=None, font_path=None, font_member=None,
                          icons=None, calibration_dir=None, policy=None, reader_options=None, **adapter_options):
    """``ScreenObserver`` prêt pour ``Engine``. Chaque morceau se fournit déjà construit ou se construit :

    - ``source`` (``FrameSource``) ou ``api`` + ``hwnd`` (``Win32FrameSource``) ; sans eux, ``DesktopApi`` réel ;
    - ``profile`` ou ``instance_dir`` (+ ``resolution``, ``version``, ``loader``, ``layout``) : profil lu en
      lecture seule, recalculé si la fenêtre change de taille ;
    - ``font`` (``GlyphFont``) ou ``font_path`` (+ ``font_member`` d'une archive) : feuille ``ascii.png`` du client ;
    - ``icons`` (``IconReader``) ou ``calibration_dir`` : calibration locale propre au profil ;
    - ``policy`` : doit exiger la relecture curseur garé (``ScreenPolicy.strict()``, valeur par défaut) ;
    - ``reader_options`` : champs de ``ReaderConfig`` (formats F3, styles, phase, ``max_speed``…) ;
    - ``adapter_options`` : ``parker``, ``auto_park``, ``burst_gap``, ``clock``, ``sleep``, ``session_prefix``,
      ``names``.
    """
    policy = ScreenPolicy.strict() if policy is None else policy
    if not isinstance(policy, ScreenPolicy) or not policy.require_parked_recheck:
        raise Uncertain("Le backend écran exige ScreenPolicy.strict() : relecture garée avant tout clic de case.")
    if source is None:
        if type(hwnd) is not int or hwnd <= 0:
            raise Uncertain("Indiquer le HWND de la fenêtre du jeu (ou fournir une source de trames).")
        if api is None:
            from runtime.minecraft_control import Windows  # import tardif : Windows seulement

            api = DesktopApi(Windows())
        source = Win32FrameSource(api, hwnd)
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
    config = ReaderConfig(font=font, icons=icons, policy=policy, **(reader_options or {}))
    return ScreenObserver(source, profile, config, profile_factory=profile_factory, calibration_dir=calibration_dir,
                          startup_problems=problems, **adapter_options)


def _source_size(source):
    """Taille cliente de la fenêtre de référence d'une source Win32 ; ``Uncertain`` si la source ne la donne pas."""
    reference = getattr(source, "reference", None)
    if reference is None:
        raise Uncertain("Indiquer la résolution (``resolution``) : la source de trames ne la fournit pas.")
    return tuple(reference.size)
