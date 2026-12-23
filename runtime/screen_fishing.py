"""Exécution de ``fish_once`` sur le backend écran (PEC-01, simulation seulement) : ports de
``minecraftia.fishing.fish_once`` branchés sur ``ScreenControl``.

Cadence : le bouchon est suivi sur la seule bande horizontale de sa zone (``grab_band``, mêmes gardes de fenêtre, de
focus et d'arrêt qu'une capture entière). La lecture réduite de F3, plus lourde que cette bande, a été mesurée à
11 ms en jeu (docs/deplacement.md) ; la cadence de la zone du bouchon reste « à qualifier ». Toute image espacée de
plus de ``fishing.MAX_GAP`` arrête le lancer sans ferrer.
"""

from runtime.minecraft_control import ControlError
from runtime.screen_tracker import ScreenTracker

from minecraftia.engine import Stopped
from minecraftia.fishing import (
    CROSSHAIR_RADIUS,
    DEFAULT_WAIT,
    FISH_SUCCESS,
    REGION,
    FishRefused,
    Setup,
    fish_once,
    read_bobber,
    read_rod_wear,
)
from minecraftia.screen_input import InputRefused, plan_keytap, resolve_binding
from minecraftia.screen_layout import pixels_of
from minecraftia.screen_reader import HudStyle
from minecraftia.screen_vitals import read_vitals
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import DEFAULT_SURVIVAL

FISH_CAPABILITIES = ("fish_once",)


def fish_offered(control):
    """Offerte seulement avec la vue de jeu prouvée, une échelle connue, la capture par bande et les sprites de santé :
    sans eux, ni la touche ni la santé ne se lisent de façon sûre."""
    observer = control.observer
    config = getattr(observer, "config", None)
    profile = getattr(observer, "profile", None)
    scale = getattr(profile, "gui_scale", None)
    return (control._game_view(observer.last_read) and scale is not None and scale.ok
            and callable(getattr(getattr(observer, "source", None), "grab_band", None))
            and getattr(config, "vitals", None) is not None)


class ScreenFishPorts:
    def __init__(self, control, before):
        self.control, self.before = control, before
        self.observer = control.observer

    def now(self):
        return self.control.inputs.clock()

    def check(self):
        try:
            self.control.inputs.desktop.check_stop()
        except ControlError as error:
            raise Stopped(str(error)) from error
        self.control.guard()

    def pause(self, seconds):
        self.control._pause(seconds)

    def _scale(self):
        return self.observer.profile.gui_scale.value

    def _health_of(self, captured):
        reading = read_vitals(captured.frame, self._scale(), captured_at=captured.captured_at,
                              sprites=self.observer.config.vitals)
        return reading.health.value if reading.health.ok else None

    def health(self):
        return self._health_of(self.observer.source.grab())

    def setup(self):
        read = self.control._break_read(self.before)
        hotbar, f3 = getattr(read, "hotbar", None), getattr(read, "f3", None)
        hand = None if hotbar is None else hotbar.main_hand
        fluid = None if f3 is None else f3.target_fluid
        captured = self.observer.source.grab()
        return Setup(game_view=self.control._game_view(read),
                     held=hand.value if hand is not None and hand.ok else None,
                     health=self._health_of(captured),
                     fluid=fluid.value[1] if fluid is not None and fluid.ok and fluid.value else None,
                     wear=self._wear(captured.frame, hotbar))

    def _wear(self, frame, hotbar):
        if hotbar is None or not hotbar.selected.ok:
            return None
        scale, style = self._scale(), HudStyle()
        width, height = -(-frame.width // scale), -(-frame.height // scale)
        x = ((width // 2 - style.width // 2) + style.pitch * hotbar.selected.value + style.interior) * scale
        y = (height - style.height + style.interior) * scale
        if x < 0 or y < 0:
            return None
        return read_rod_wear(pixels_of(frame)[y:y + 16 * scale, x:x + 16 * scale], scale)

    def view(self):
        width, height = self.observer.profile.resolution
        x0, x1 = int(REGION[0] * width), int(REGION[2] * width)
        y0, y1 = int(REGION[1] * height), int(REGION[3] * height)
        captured = self.observer.source.grab_band(y0, y1 - y0)
        rgb = pixels_of(captured.frame)[:, x0:x1]
        return rgb, captured.captured_at, (width / 2 - x0, height / 2 - y0), self._scale()

    def tilt(self, dpitch):
        """Un regard vertical (``look_by``, même circuit que ``scan_area``), prouvé par F3."""
        result = self.control.look_by(dpitch=dpitch)
        if self.control._tracker is not None:
            self.control._tracker.layout = None  # le regard a changé : lignes de F3 à repérer de nouveau
        return result.status == "aligned"

    def aim(self):
        if self.control._tracker is None:
            self.control._tracker = ScreenTracker(self.observer)
        try:
            reading = self.control._tracker.read()
        except (FocusLost, Stopped):
            raise
        except Uncertain:
            return None
        if not (reading.usable and reading.position.ok and reading.yaw.ok and reading.pitch.ok):
            return None
        return tuple(reading.position.value), reading.yaw.value, reading.pitch.value

    def press_use(self):
        self.control.last_input = self.control.inputs.run(plan_keytap(self.observer.profile, "key.use"))


def fish_request(control):
    """Refus qui ne demandent aucune lecture : effet en attente, raccourci « utiliser » inconnu."""
    if control.stack_pending is not None:
        raise InputRefused("pending", "Un effet reste sans preuve : aucune entrée.")
    resolve_binding(control.observer.profile, "key.use")


def run_fish(control, action, before, ports=None):
    """Un lancer. Issue dans ``control.last_fish`` ; refus sans entrée : ``InputRefused``. Arrêt d'urgence et perte de
    focus remontent tels quels, la ligne éventuellement restée à l'eau est signalée et rien n'est envoyé ensuite."""
    control.last_fish = report = {}
    control._internal_request(action)
    fish_request(control)
    limits = getattr(control, "survival_limits", None) or DEFAULT_SURVIVAL
    try:
        fish_once(ports or ScreenFishPorts(control, before), report,
                  wait_seconds=action.seconds or DEFAULT_WAIT, min_health=limits.min_health)
    except FishRefused as refusal:
        report["reason"] = refusal.code
        raise InputRefused(refusal.code, str(refusal)) from refusal
    except InputRefused as error:  # avant ``Stopped`` : ``InputStopped`` est aussi un arrêt
        report["reason"] = "stopped" if isinstance(error, Stopped) else error.code
        emitted = getattr(error, "emitted", None)  # ``None`` : refus de plan, sinon ``InputAborted``
        if not report.get("cast"):
            report["line_in_water"] = None if emitted else False
            raise
        report["line_in_water"] = None
        # Le lancer est parti : même si ce plan-ci n'a rien émis, l'action reste à réconcilier.
        if emitted is None:
            raise Uncertain(f"{error.code} : {error}") from error
        raise type(error)(error.code, str(error), emitted=True, completed=error.completed, ended_at=error.ended_at,
                          released=error.released, release_errors=error.release_errors) from error
    except (Stopped, FocusLost) as error:
        report["reason"] = "stopped" if isinstance(error, Stopped) else "focus_lost"
        _forget_line(report)
        raise
    except Uncertain as error:
        if report.get("line_in_water") is False:  # aucune entrée : refus simple, rien en attente
            report["reason"] = "observation_unavailable"
            raise InputRefused("observation_unavailable", f"observation_unavailable : {error}") from error
        report["reason"] = "observation_unavailable"
        _forget_line(report)
        raise
    control._journal("verification", "fish_once", report["reason"],
                     f"{report['outcome']} ; ligne à l'eau : {report['line_in_water']} ; {report['samples']} images, "
                     f"écart maximal {report['max_gap']} s.")


def _forget_line(report):
    """Après une interruption, ce qui est à l'eau n'est plus su : une relecture seule le dira."""
    if report.get("line_in_water") is not False:
        report["line_in_water"] = None


def fish_proven(control):
    """Preuve pour le moteur : un compte rendu de lancer existe (``with_fish`` juge ensuite son issue). Ligne inconnue
    après une interruption : le bouchon est relu, sans aucune entrée ; vu : à l'eau ; sinon toujours inconnu."""
    report = control.last_fish
    if not report or "outcome" not in report:
        raise Uncertain("Aucun compte rendu du lancer : relire, aucun renvoi.")
    if report["outcome"] in FISH_SUCCESS or report["line_in_water"] is not None:
        return
    try:
        rgb, _, center, scale = ScreenFishPorts(control, None).view()
    except Uncertain:
        return
    if read_bobber(rgb, center, CROSSHAIR_RADIUS * scale).status == "found":
        report["line_in_water"] = True
