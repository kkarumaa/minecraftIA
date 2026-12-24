"""Icônes d'effets relues en vue de jeu, sans aucune entrée (SUB-01, docs/eau-et-bateaux.md, tâche D1). Les décisions
sont dans ``minecraftia.effects``.

``Breath`` suit la respiration aquatique pendant une plongée : à **chaque** lecture du nageur, la bande du haut de la
fenêtre est relue et ``EffectBook`` mis à jour. Rien n'est capturé tant qu'aucune durée n'a été lue dans l'inventaire :
la plongée ordinaire est inchangée.
"""

from runtime.client_files import decode_png, open_resource_stack

from minecraftia.effects import (
    HARMFUL_BAND,
    HUD_BAND,
    WATER_BREATHING,
    EffectSprites,
    build_effects,
    read_fatigue,
    read_icons,
)
from minecraftia.engine import Stopped
from minecraftia.state import FocusLost, Uncertain


def load_effects(client_jar, resource_sources=()):
    """``EffectSprites`` des ressources du client, en lecture seule ; vide si elles sont indisponibles : aucun effet
    n'est alors jamais lu."""
    try:
        stack, _ = open_resource_stack(client_jar, resource_sources)
        if stack is None:
            return EffectSprites()
        with stack:
            return build_effects(stack.read, decode_png)
    except (Uncertain, OSError, ValueError):
        return EffectSprites()


def effect_sprites(control):
    """Icônes de la session, lues une fois dans les ressources qui servent déjà à identifier les objets."""
    if control.effect_icons is None:
        source = getattr(control.observer, "identity", None)
        jar, packs = getattr(source, "client_jar", None), getattr(source, "resource_sources", ())
        control.effect_icons = load_effects(jar, packs) if source is not None else EffectSprites()
    return control.effect_icons


def look_icons(control):
    """``(effets vus, heure de la capture)`` sur une bande neuve du haut de la fenêtre. ``Uncertain`` si elle ne peut
    pas être prise ; arrêt d'urgence et focus perdu remontent tels quels."""
    observer, sprites = control.observer, effect_sprites(control)
    grab, scale = getattr(getattr(observer, "source", None), "grab_band", None), observer.profile.gui_scale
    if not len(sprites) or grab is None or not scale.ok:
        raise Uncertain("Icônes d'effets non lisibles dans cette session.")
    captured = grab(0, HUD_BAND * scale.value)
    return read_icons(captured.frame, scale.value, sprites, observer.config.f3_style.color), captured.captured_at


def look_fatigue(control):
    """Fatigue de minage d'après son icône (D8) : ``True`` (vue), ``False`` (absence lue) ou ``None`` (inconnue :
    icône douteuse ou couverte, bande ou ressources illisibles). Arrêt d'urgence et focus perdu remontent."""
    observer, sprites = control.observer, effect_sprites(control)
    grab = getattr(getattr(observer, "source", None), "grab_band", None)
    if not sprites.harmful or grab is None or not observer.profile.gui_scale.ok:
        return None
    scale = observer.profile.gui_scale.value
    try:
        captured = grab(0, HARMFUL_BAND * scale)
    except (Stopped, FocusLost):
        raise
    except Uncertain:
        return None
    return read_fatigue(captured.frame, scale, sprites, observer.config.f3_style.color)


class Breath:
    """Respiration aquatique prouvée. ``book`` : ``EffectBook`` de la session ; ``look()`` : ``look_icons``."""

    def __init__(self, book, look):
        self.book, self.look = book, look

    def refresh(self):
        """Relit l'icône si une durée est connue. Lecture impossible : l'effet est oublié aussitôt."""
        if WATER_BREATHING not in self.book.durations:
            return
        try:
            names, at = self.look()
        except (Stopped, FocusLost):
            self.book.forget()
            raise
        except Uncertain:
            self.book.forget()
        else:
            self.book.note_icons(names, at)

    def deadline(self, now):
        """Heure jusqu'à laquelle l'effet compte (durée restante moins 10 s), ou ``None``."""
        return self.book.deadline(WATER_BREATHING, now)

    def reader(self, inner):
        return _BreathReader(inner, self)


class _BreathReader:
    """Lecteur du nageur, suivi à chaque lecture d'une relecture de l'icône."""

    def __init__(self, inner, breath):
        self.inner, self.breath = inner, breath

    def read(self):
        reading = self.inner.read()
        self.breath.refresh()
        return reading


def breath_of(control, session):
    """``Breath`` d'une plongée. Autre session d'observation (monde, saut de position) : durées oubliées."""
    if control.effects.session != session:
        control.effects.forget()
    return Breath(control.effects, lambda: look_icons(control))


__all__ = ["Breath", "breath_of", "effect_sprites", "load_effects", "look_fatigue", "look_icons"]
