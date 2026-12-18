"""Native desktop capture and lossless PNG output (Pillow)."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    rgb: bytes

    @property
    def size(self):
        return self.width, self.height

    def uniform(self):
        return self.rgb == self.rgb[:3] * (self.width * self.height)

    def patch(self, x, y, radius=3):
        stride = self.width * 3
        return b"".join(self.rgb[row * stride + (x - radius) * 3:row * stride + (x + radius + 1) * 3]
                        for row in range(y - radius, y + radius + 1))

    def resize_to_width(self, width):
        if width >= self.width:
            return self
        height = max(1, round(self.height * width / self.width))
        stride = self.width * 3
        offsets = [x * self.width // width * 3 for x in range(width)]
        rows = []
        for y in range(height):
            start = y * self.height // height * stride
            row = self.rgb[start:start + stride]
            rows.append(b"".join(row[offset:offset + 3] for offset in offsets))
        return Frame(width, height, b"".join(rows))

    def save(self, path):
        """PNG RVB 8 bits sans perte (compression rapide), écrit par Pillow."""
        Image.frombytes("RGB", self.size, bytes(self.rgb)).save(path, format="PNG", compress_level=1)


class BitmapInfo(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("width", W.LONG), ("height", W.LONG),
        ("planes", W.WORD), ("bits", W.WORD), ("compression", W.DWORD),
        ("image_size", W.DWORD), ("x_density", W.LONG), ("y_density", W.LONG),
        ("colors", W.DWORD), ("important", W.DWORD),
    ]


class ScreenCapture:
    def __init__(self, desktop):
        self.u = desktop.u
        self.gdi = C.WinDLL("gdi32", use_last_error=True)
        bind = desktop._bind
        handle = W.HANDLE
        bind(self.u, "GetDC", [W.HWND], handle)
        bind(self.u, "ReleaseDC", [W.HWND, handle], C.c_int)
        bind(self.gdi, "CreateCompatibleDC", [handle], handle)
        bind(self.gdi, "DeleteDC", [handle], W.BOOL)
        bind(self.gdi, "CreateDIBSection",
             [handle, C.POINTER(BitmapInfo), W.UINT, C.POINTER(C.c_void_p), handle, W.DWORD], handle)
        bind(self.gdi, "SelectObject", [handle, handle], handle)
        bind(self.gdi, "DeleteObject", [handle], W.BOOL)
        bind(self.gdi, "BitBlt", [handle, C.c_int, C.c_int, C.c_int, C.c_int,
                                  handle, C.c_int, C.c_int, W.DWORD], W.BOOL)
        bind(self.gdi, "GdiFlush", [], W.BOOL)

    def grab(self, box):
        x, y, right, bottom = box
        width, height = right - x, bottom - y
        source = self.u.GetDC(None)
        if not source:
            raise OSError("Impossible de lire le bureau Windows.")
        memory = bitmap = previous = None
        try:
            memory = self.gdi.CreateCompatibleDC(source)
            if not memory:
                raise OSError("Impossible de préparer la capture Windows.")
            info = BitmapInfo(C.sizeof(BitmapInfo), width, -height, 1, 32)
            pixels = C.c_void_p()
            bitmap = self.gdi.CreateDIBSection(memory, C.byref(info), 0, C.byref(pixels), None, 0)
            if not bitmap or not pixels:
                raise OSError("Impossible de créer le tampon de capture Windows.")
            selected = self.gdi.SelectObject(memory, bitmap)
            if selected in (None, C.c_void_p(-1).value):
                raise OSError("Impossible de sélectionner le tampon de capture.")
            previous = selected
            if (not self.gdi.BitBlt(memory, 0, 0, width, height, source, x, y, 0x40CC0020)
                    or not self.gdi.GdiFlush()):
                raise OSError("La copie des pixels du bureau a échoué.")
            rgb = bgrx_to_rgb(pixels.value, width * height)  # copie avant la libération du tampon
        finally:
            if previous:
                self.gdi.SelectObject(memory, previous)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory:
                self.gdi.DeleteDC(memory)
            self.u.ReleaseDC(None, source)
        return Frame(width, height, rgb)


def bgrx_to_rgb(address, count):
    """Octets RVB (``bytes``) de ``count`` pixels BGRX lus à ``address`` (tampon d'une section DIB 32 bits).

    Une seule copie par canal dans un tableau numpy (~4 ms à 2752 x 1104, contre ~11 ms pour l'ancienne copie par
    tranches d'octets) ; le résultat est identique octet pour octet."""
    bgrx = np.frombuffer((C.c_ubyte * (count * 4)).from_address(address), dtype=np.uint8).reshape(count, 4)
    rgb = np.empty((count, 3), dtype=np.uint8)
    rgb[:, 0] = bgrx[:, 2]
    rgb[:, 1] = bgrx[:, 1]
    rgb[:, 2] = bgrx[:, 0]
    return rgb.tobytes()
