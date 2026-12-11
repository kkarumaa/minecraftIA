"""Frontière runtime/src du backend d'observation par écran (lot 0, section 1.2 de docs/observation-ecran.md).

Ce module ne dépend d'aucun code de ``runtime/`` : ``runtime.win_capture.Frame`` satisfait ``FrameLike``
structurellement, et la source de trames Win32 (lot L1) implémente ``FrameSource``.
"""

import math
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .state import Uncertain


@runtime_checkable
class FrameLike(Protocol):
    """Trame RGB 8 bits, 3 octets par pixel, lignes contiguës, de haut en bas."""

    width: int
    height: int
    rgb: bytes


@dataclass(frozen=True)
class Rect:
    """Rectangle en pixels client : ``right`` et ``bottom`` exclus."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self):
        if any(type(value) is not int for value in (self.x, self.y, self.width, self.height)):
            raise Uncertain("Un rectangle exige des entiers.")
        if self.width <= 0 or self.height <= 0:
            raise Uncertain("Un rectangle exige une largeur et une hauteur positives.")

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height

    @property
    def center(self):
        return self.x + self.width // 2, self.y + self.height // 2

    def contains(self, point):
        return self.x <= point[0] < self.right and self.y <= point[1] < self.bottom

    def within(self, width, height):
        return self.x >= 0 and self.y >= 0 and self.right <= width and self.bottom <= height


def frame_ok(frame):
    """Vrai si la trame est cohérente : dimensions positives et longueur exacte du tampon."""
    return (isinstance(frame, FrameLike) and type(frame.width) is int and type(frame.height) is int
            and frame.width > 0 and frame.height > 0 and isinstance(frame.rgb, (bytes, bytearray))
            and len(frame.rgb) == frame.width * frame.height * 3)


def region(frame, rect):
    """Recadrage pur : octets RGB de ``rect`` (ligne par ligne), sans modifier ``Frame``."""
    if not frame_ok(frame):
        raise Uncertain("Trame invalide.")
    if not rect.within(frame.width, frame.height):
        raise Uncertain("Région hors de la trame.")
    stride = frame.width * 3
    return b"".join(frame.rgb[row * stride + rect.x * 3:row * stride + rect.right * 3]
                    for row in range(rect.y, rect.bottom))


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    title: str
    client_box: tuple[int, int, int, int]  # gauche, haut, droite, bas
    dpi: int | None
    foreground: bool
    minimized: bool

    @property
    def size(self):
        left, top, right, bottom = self.client_box
        return right - left, bottom - top

    def same_window(self, other):
        """Même fenêtre, même processus, même rectangle client."""
        return (self.hwnd, self.pid, self.client_box) == (other.hwnd, other.pid, other.client_box)


@dataclass(frozen=True)
class CursorState:
    """État du curseur système (GetCursorInfo), indépendant de l'image."""

    showing: bool  # False quand GLFW capture la souris en jeu (à qualifier)
    client_xy: tuple[int, int] | None


@dataclass(frozen=True)
class CapturedFrame:
    seq: int  # compteur monotone du backend
    frame: FrameLike
    window: WindowIdentity
    cursor: CursorState
    captured_at: float  # time.monotonic(), pris juste avant la copie des pixels
    captured_wall: float

    def __post_init__(self):
        if (type(self.seq) is not int or self.seq < 0
                or not all(isinstance(t, (int, float)) and math.isfinite(t)
                           for t in (self.captured_at, self.captured_wall))):
            raise Uncertain("Trame capturée : compteur ou horodatage invalide.")
        if not frame_ok(self.frame):
            raise Uncertain("Trame capturée : pixels incohérents avec les dimensions.")


class FrameSource(Protocol):
    """Seule couche qui touche Win32 (runtime/)."""

    def grab(self, *, not_before: float = 0.0) -> CapturedFrame:
        """Rejette (``Uncertain``) toute trame capturée avant la barrière ``not_before`` (monotonic)."""
        ...

    def guard(self) -> None:
        """Arrêt d'urgence et identité ou focus de la fenêtre ; lève ``Stopped`` ou ``Uncertain``."""
        ...
