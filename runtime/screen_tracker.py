"""Suivi par lecture réduite de F3 (lot N1 du déplacement, docs/deplacement.md).

``ScreenTracker`` étalonne la bande de F3 sur une trame entière (lignes de position, d'orientation et de bloc visé),
puis lit seulement cette bande (``Win32FrameSource.grab_band`` et ``minecraftia.screen_track.read_track``). Aucune
entrée n'est envoyée. Une lecture non ``usable`` (ligne sortie de la bande, fenêtre redimensionnée, échelle changée)
efface l'étalonnage : l'appelant refait une lecture complète, et le suiveur s'étalonne de nouveau au prochain appel.
"""

from minecraftia.engine import Stopped
from minecraftia.screen_f3 import f3_reader, scan_f3
from minecraftia.screen_track import read_track, track_layout
from minecraftia.state import FocusLost, Uncertain


def aimed_block(control):
    """``(bloc visé, identifiant)`` par une lecture réduite neuve, sans entrée, ou ``None`` si l'un des deux n'est pas
    lu. La lecture complète ne le donne pas : ``target_type`` (``F3Format.block_type``) ne nomme que coffre, établi,
    four et lit, et vaut ``None``, valide, pour tout autre bloc. Arrêt d'urgence et focus perdu remontent."""
    if control._tracker is None:
        control._tracker = ScreenTracker(control.observer)
    control._tracker.layout = None  # le regard a pu changer : lignes de F3 à repérer de nouveau
    try:
        track = control._tracker.read()
    except (Stopped, FocusLost):
        raise
    except Uncertain:
        return None
    seen, name = track.target_block, track.target_id
    if not (track.usable and seen.ok and seen.value is not None and name.ok and name.value):
        return None
    return tuple(seen.value), name.value


class ScreenTracker:
    """Lecture réduite pour un ``ScreenObserver`` (ou tout adaptateur qui expose ``source``, ``profile`` et
    ``config`` : ``ReaderConfig``)."""

    def __init__(self, observer, lead=False):
        self.observer, self.lead = observer, lead  # ``lead`` : lire aussi la première propriété du bloc visé
        self.layout = None
        self.sighted = None  # dernier étalonnage où un bloc était visé : lui seul sait prouver que plus rien ne l'est
        self.reader = None
        self.calibrations = 0

    def calibrate(self):
        """Bande déduite d'une trame entière. ``Uncertain`` si F3 ne montre pas les lignes de position. Sans ligne de
        bloc visé (regard vers le ciel), l'étalonnage précédent qui en avait une est repris : la lecture vérifie alors
        son ancre et la rangée vide (``nothing_targeted``) ; une trame seule ne prouve pas cette absence."""
        observer = self.observer
        profile, config = observer.profile, observer.config
        if not profile.gui_scale.ok:
            raise Uncertain("Lecture réduite impossible : échelle d'interface non validée.")
        captured = observer.source.grab()
        size = (captured.frame.width, captured.frame.height)
        if tuple(profile.resolution) != size:
            raise Uncertain("Lecture réduite impossible : profil calculé pour une autre taille de fenêtre.")
        scale = profile.gui_scale.value
        reader = f3_reader(config.font, scale, style=config.f3_style)
        scan = scan_f3(captured.frame, reader, config.f3_geometry, captured.captured_at)
        self.layout = track_layout(scan.texts, size, scale, fmt=config.f3_format, geometry=config.f3_geometry,
                                   lead=self.lead)
        if self.layout.target_row is not None:
            self.sighted = self.layout
        elif self.sighted is not None and (self.sighted.size, self.sighted.scale) == (self.layout.size, scale):
            self.layout = self.sighted
        self.reader = reader
        self.calibrations += 1
        return self.layout

    def read(self):
        """``TrackReading`` de la bande ; s'étalonne d'abord si besoin."""
        if self.layout is None:
            self.calibrate()
        observer, layout = self.observer, self.layout
        config = observer.config
        top, height = layout.band
        captured = observer.source.grab_band(top, height)
        reading = read_track(captured.frame, layout, observer.profile, captured_at=captured.captured_at,
                             font=config.font, style=config.f3_style, fmt=config.f3_format,
                             checks=config.f3_checks, seq=captured.seq, reader=self.reader)
        if not reading.usable:
            if layout is self.sighted:
                self.sighted = None
            self.layout = None
        return reading
