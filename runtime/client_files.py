"""Lecture seule des fichiers du client Minecraft (``options.txt``) et disposition clavier Windows (lot L2).

Aucun chemin n'est codé en dur : le dossier de l'instance est fourni par l'appelant (configuration
``client.game_dir`` ou ligne de commande du processus). Le fichier n'est jamais ouvert en écriture.
"""

import ctypes as C
import os
from ctypes import wintypes as W
from pathlib import Path

from minecraftia.screen_observation import Problem
from minecraftia.screen_profile import (
    EXTENDED_FLAG,
    REQUIRED_ACTIONS,
    OptionsReading,
    build_client_profile,
    is_mouse_code,
    parse_options,
    physical_key_code,
    split_key_code,
)

MAX_OPTIONS_BYTES = 1 << 20  # un options.txt réel fait quelques Ko ; au-delà, on ne le tient pas pour tel
# Sous-dossiers usuels d'un lanceur contenant le dossier de jeu (ni modpack ni lanceur précis).
GAME_SUBDIRS = ("", ".minecraft", "minecraft")


def locate_options(instance_dir):
    """Chemin d'``options.txt`` dans le dossier d'instance (ou l'un de ses sous-dossiers usuels), sinon None."""
    if not instance_dir:
        return None
    base = Path(instance_dir)
    for sub in GAME_SUBDIRS:
        candidate = base / sub / "options.txt"
        if candidate.is_file():
            return candidate
    return None


def read_options(instance_dir):
    """Lit et analyse ``options.txt`` en lecture seule ; ne lève jamais pour un fichier absent ou illisible."""
    path = locate_options(instance_dir)
    if path is None:
        return OptionsReading(found=False, problems=(Problem("masked", "options.txt", "fichier introuvable"),))
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_OPTIONS_BYTES + 1)
        if len(data) > MAX_OPTIONS_BYTES:
            raise ValueError("fichier anormalement volumineux")
        text = data.decode("utf-8")  # strict : un octet invalide rend le fichier illisible, jamais « réparé »
    except (OSError, ValueError) as error:
        return OptionsReading(found=False, problems=(Problem("unreadable", "options.txt", type(error).__name__),))
    return parse_options(text)


class WindowsKeyboardLayout:
    """Disposition clavier active d'un fil de fenêtre, via user32 (MapVirtualKeyExW) ; aucune entrée envoyée."""

    MAPVK_VSC_TO_VK_EX = 3
    MAPVK_VK_TO_CHAR = 2

    def __init__(self, hwnd=None):
        if os.name != "nt":
            raise OSError("Windows requis.")
        self._user32 = C.WinDLL("user32", use_last_error=True)
        self._user32.GetKeyboardLayout.argtypes = [W.DWORD]
        self._user32.GetKeyboardLayout.restype = W.HANDLE
        self._user32.MapVirtualKeyExW.argtypes = [W.UINT, W.UINT, W.HANDLE]
        self._user32.MapVirtualKeyExW.restype = W.UINT
        self._user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        self._user32.GetWindowThreadProcessId.restype = W.DWORD
        thread = self._user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
        self._hkl = self._user32.GetKeyboardLayout(thread)

    @property
    def layout_id(self):
        """Identifiant de langue de la disposition (mot bas du HKL), ex. ``040c`` ; pour le journal seulement."""
        return f"{(self._hkl or 0) & 0xFFFF:04x}"

    def scan_to_vk(self, code):
        """Code clavier (scancode | EXTENDED_FLAG) -> touche virtuelle de la disposition, 0 si aucune."""
        scan, extended = split_key_code(code)
        return int(self._user32.MapVirtualKeyExW(scan | (EXTENDED_FLAG if extended else 0),
                                                 self.MAPVK_VSC_TO_VK_EX, self._hkl))

    def label(self, code):
        """Caractère affiché par la touche dans cette disposition (ex. ``z`` pour ``key.keyboard.w`` en AZERTY)."""
        vk = self.scan_to_vk(code)
        if not vk:
            return None
        char = int(self._user32.MapVirtualKeyExW(vk, self.MAPVK_VK_TO_CHAR, self._hkl)) & 0x7FFFFFFF
        return chr(char).lower() if char else None


def layout_checked_resolver(layout):
    """Résolveur de touches vérifié par la disposition : ``layout.scan_to_vk(code)`` doit être non nul.

    Le scancode envoyé reste physique (identique sur AZERTY et QWERTY, voir ``screen_profile._KEYBOARD``) ; la
    disposition sert de garde-fou (touche inexistante sur ce clavier) et de libellé. ``layout`` est
    injectable : tout objet doté de ``scan_to_vk``.
    """
    def resolve(name):
        code = physical_key_code(name)
        if code is None or is_mouse_code(code):
            return code
        return code if layout.scan_to_vk(code) else None
    return resolve


def load_client_profile(instance_dir, resolution, *, version=None, loader=None, layout=None,
                        required_actions=REQUIRED_ACTIONS):
    """Profil client depuis le dossier d'instance : lecture seule d'options.txt, puis calcul pur."""
    reading = read_options(instance_dir)
    resolver = layout_checked_resolver(layout) if layout is not None else physical_key_code
    return build_client_profile(reading, resolution, version=version, loader=loader, key_resolver=resolver,
                                required_actions=required_actions)
