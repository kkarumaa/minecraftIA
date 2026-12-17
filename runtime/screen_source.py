"""Source de trames Win32 du backend d'observation par écran (lot L1, docs/observation-ecran.md 1.2 et 2.4).

Implémente ``minecraftia.screen_contracts.FrameSource`` : capture du rectangle client d'une fenêtre choisie,
identité de fenêtre, état du curseur système, numéro de séquence, horodatages, barrière ``not_before`` et
garde (arrêt d'urgence, changement de fenêtre). Aucune entrée clavier ou souris n'est jamais émise ici.

Les appels Windows passent par un objet ``api`` injectable (``DesktopApi`` en production), ce qui permet de
tester toute la logique avec des fonctions simulées.
"""

import ctypes as C
import time
from ctypes import wintypes as W

from runtime.minecraft_control import ControlError
from runtime.win_capture import ScreenCapture

from minecraftia.engine import Stopped
from minecraftia.screen_contracts import CapturedFrame, CursorState, WindowIdentity, frame_ok
from minecraftia.state import FocusLost, Uncertain

CURSOR_SHOWING = 0x1
CURSOR_SUPPRESSED = 0x2
DEFAULT_MAX_WAIT = 1.0
WAIT_STEP = 0.05  # borne de réaction à l'arrêt pendant l'attente de la barrière (<= 100 ms)


class _CursorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), ("cursor", W.HANDLE), ("point", W.POINT)]


class DesktopApi:
    """Appels Win32 réels, en lecture seule, au-dessus de ``runtime.minecraft_control.Windows``."""

    def __init__(self, desktop):
        self.desktop = desktop
        self.u = C.WinDLL("user32", use_last_error=True)
        self.u.GetCursorInfo.argtypes, self.u.GetCursorInfo.restype = [C.POINTER(_CursorInfo)], W.BOOL
        self.u.GetDpiForWindow.argtypes, self.u.GetDpiForWindow.restype = [W.HWND], W.UINT
        self.capturer = ScreenCapture(desktop)

    def window(self, hwnd):
        """Dictionnaire ``exists, pid, title, foreground, minimized`` (appels légers)."""
        u = self.desktop.u
        if not u.IsWindow(hwnd):
            return {"exists": False, "pid": 0, "title": "", "foreground": False, "minimized": False}
        buf = C.create_unicode_buffer(u.GetWindowTextLengthW(hwnd) + 1)
        u.GetWindowTextW(hwnd, buf, len(buf))
        return {"exists": True, "pid": self.desktop.pid(hwnd), "title": buf.value,
                "foreground": u.GetForegroundWindow() == hwnd, "minimized": bool(u.IsIconic(hwnd))}

    def client_box(self, hwnd):
        return self.desktop.client_box({"hwnd": hwnd})

    def dpi(self, hwnd):
        try:
            value = int(self.u.GetDpiForWindow(hwnd))
        except (AttributeError, OSError):
            return None
        return value or None

    def cursor(self):
        """``(showing, (x, y) écran)`` d'après GetCursorInfo."""
        info = _CursorInfo(C.sizeof(_CursorInfo))
        if not self.u.GetCursorInfo(C.byref(info)):
            raise OSError("GetCursorInfo a échoué.")
        showing = bool(info.flags & CURSOR_SHOWING) and not info.flags & CURSOR_SUPPRESSED
        return showing, (info.point.x, info.point.y)

    def capture(self, box):
        return self.capturer.grab(box)

    def check_stop(self):
        self.desktop.check_stop()


class Win32FrameSource:
    """``FrameSource`` pour une fenêtre donnée ; la fenêtre de référence est fixée à la construction."""

    def __init__(self, api, hwnd, *, clock=time.monotonic, wall=time.time, sleep=time.sleep,
                 max_wait=DEFAULT_MAX_WAIT):
        self.api, self.hwnd = api, hwnd
        self.clock, self.wall, self.sleep, self.max_wait = clock, wall, sleep, max_wait
        self.seq = 0
        self.reference = self.identity()

    def accept_current_window(self):
        """Adopte explicitement la fenêtre actuelle (par exemple après un redimensionnement voulu)."""
        self.reference = self.identity()
        return self.reference

    def identity(self):
        """Identité courante ; lève ``Uncertain`` si la fenêtre est absente, réduite ou sans rectangle client."""
        try:
            state = self.api.window(self.hwnd)
            if not state["exists"]:
                raise Uncertain("La fenêtre du client n'existe plus.")
            if state["minimized"]:
                raise Uncertain("La fenêtre du client est réduite.")
            box = tuple(self.api.client_box(self.hwnd))
            dpi = self.api.dpi(self.hwnd)
        except (ControlError, OSError) as exc:
            raise Uncertain(f"Identité de la fenêtre illisible : {exc}") from exc
        return WindowIdentity(self.hwnd, state["pid"], state["title"], box, dpi,
                              state["foreground"], state["minimized"])

    def _stop(self):
        try:
            self.api.check_stop()
        except Stopped:
            raise
        except ControlError as exc:
            raise Stopped(str(exc)) from exc

    def _checked_identity(self):
        current = self.identity()
        if not current.same_window(self.reference):
            raise Uncertain("La fenêtre du client a changé (identifiant, processus ou rectangle client).")
        if not current.foreground:
            raise FocusLost("La fenêtre du client n'est plus au premier plan.")
        return current

    def guard(self):
        self._stop()
        self._checked_identity()

    def _cursor(self, box):
        try:
            showing, (x, y) = self.api.cursor()
        except OSError as exc:
            raise Uncertain(f"État du curseur illisible : {exc}") from exc
        left, top, right, bottom = box
        client = (x - left, y - top) if showing and left <= x < right and top <= y < bottom else None
        return CursorState(bool(showing), client)

    def _wait_until(self, not_before):
        deadline = self.clock() + self.max_wait
        while self.clock() < not_before:
            if not_before > deadline:
                raise Uncertain("Barrière d'observation trop éloignée : trame refusée.")
            self.guard()
            self.sleep(min(WAIT_STEP, max(not_before - self.clock(), 0.0)))

    def grab(self, *, not_before=0.0):
        self.guard()
        self._wait_until(not_before)
        before = self._checked_identity()
        self._stop()
        captured_at = self.clock()
        captured_wall = self.wall()
        if captured_at < not_before:
            raise Uncertain("Trame antérieure à la barrière d'observation.")
        try:
            frame = self.api.capture(before.client_box)
        except (ControlError, OSError) as exc:
            raise Uncertain(f"Capture impossible : {exc}") from exc
        if not frame_ok(frame) or (frame.width, frame.height) != before.size:
            raise Uncertain("Capture incohérente avec le rectangle client : trame rejetée.")
        self._stop()
        after = self._checked_identity()
        if after != before:
            raise Uncertain("La fenêtre a changé pendant la capture : trame rejetée.")
        cursor = self._cursor(after.client_box)
        self.seq += 1
        return CapturedFrame(self.seq, frame, after, cursor, captured_at, captured_wall)

    def grab_band(self, top, height):
        """Bande horizontale de la zone client (lecture réduite de F3, docs/deplacement.md) : rangées ``top`` à
        ``top + height`` sur toute la largeur, avec les mêmes gardes que ``grab`` (arrêt d'urgence, même fenêtre au
        premier plan avant et après la capture). La trame rendue a la hauteur de la bande."""
        before = self._checked_identity()
        self._stop()
        left, client_top, right, bottom = before.client_box
        if (type(top) is not int or type(height) is not int or top < 0 or height < 1
                or client_top + top + height > bottom):
            raise Uncertain("Bande hors de la zone client : trame refusée.")
        captured_at = self.clock()
        captured_wall = self.wall()
        try:
            frame = self.api.capture((left, client_top + top, right, client_top + top + height))
        except (ControlError, OSError) as exc:
            raise Uncertain(f"Capture impossible : {exc}") from exc
        if not frame_ok(frame) or (frame.width, frame.height) != (right - left, height):
            raise Uncertain("Capture incohérente avec la bande demandée : trame rejetée.")
        self._stop()
        after = self._checked_identity()
        if after != before:
            raise Uncertain("La fenêtre a changé pendant la capture : trame rejetée.")
        self.seq += 1
        return CapturedFrame(self.seq, frame, after, CursorState(False, None), captured_at, captured_wall)
