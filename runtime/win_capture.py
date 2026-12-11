"""Native desktop capture and lossless PNG output, using the Python standard library."""

import ctypes as C
import struct
import zlib
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path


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
        def chunk(name, data):
            return (struct.pack(">I", len(data)) + name + data
                    + struct.pack(">I", zlib.crc32(name + data)))

        stride = self.width * 3
        rows = b"".join(b"\x00" + self.rgb[i:i + stride]
                        for i in range(0, len(self.rgb), stride))
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                               + chunk(b"IDAT", zlib.compress(rows, level=1)) + chunk(b"IEND", b""))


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
            bgrx = C.string_at(pixels, width * height * 4)
        finally:
            if previous:
                self.gdi.SelectObject(memory, previous)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory:
                self.gdi.DeleteDC(memory)
            self.u.ReleaseDC(None, source)
        rgb = bytearray(width * height * 3)
        rgb[0::3] = bgrx[2::4]
        rgb[1::3] = bgrx[1::4]
        rgb[2::3] = bgrx[0::4]
        return Frame(width, height, bytes(rgb))
