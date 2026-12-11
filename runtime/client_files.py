"""Lecture seule des fichiers du client Minecraft (``options.txt``) et disposition clavier Windows (lot L2).

Aucun chemin n'est codé en dur : le dossier de l'instance est fourni par l'appelant (configuration
``client.game_dir`` ou ligne de commande du processus). Le fichier n'est jamais ouvert en écriture.
"""

import ctypes as C
import hashlib
import json
import os
import re
import struct
import zipfile
import zlib
from ctypes import wintypes as W
from pathlib import Path

import numpy as np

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
from minecraftia.screen_text import PixelSheet
from minecraftia.state import Uncertain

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


# --------------------------------------------------------------------------------------------------
# Feuilles de glyphes (lot L3) : décodage PNG (bibliothèque standard) et lecture seule des fichiers du client.
# --------------------------------------------------------------------------------------------------

MAX_PNG_BYTES = 16 << 20  # une feuille de police fait quelques Ko ; au-delà, on ne la tient pas pour telle
MAX_PNG_PIXELS = 4096 * 4096
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}  # type de couleur -> canaux avant conversion


def decode_png(data):
    """PNG non entrelacé -> ``PixelSheet`` (1, 3 ou 4 canaux).

    8 bits : gris, gris+alpha, RVB, RVBA, palette. Gris et palette acceptent aussi 1, 2 et 4 bits (``ascii.png`` de
    1.20.6 : 1 bit, palette de deux entrées avec ``tRNS``). Le gris+alpha devient RVBA ; la palette devient RVB, ou
    RVBA si le fichier porte une transparence ; le gris sous 8 bits est ramené à 0-255. Les sommes de contrôle sont
    vérifiées. Tout le reste (profondeur 16, entrelacement, ``tRNS`` d'un gris sous 8 bits, fichier tronqué ou
    incohérent) lève ``Uncertain`` : une feuille de police douteuse n'est jamais « réparée ».
    """
    if not isinstance(data, (bytes, bytearray)) or bytes(data[:8]) != PNG_SIGNATURE:
        raise Uncertain("PNG : signature absente.")
    chunks, position = [], 8
    while position < len(data):
        if position + 12 > len(data):
            raise Uncertain("PNG : fichier tronqué.")
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        body = bytes(data[position + 8:position + 8 + length])
        crc = data[position + 8 + length:position + 12 + length]
        if len(body) != length or len(crc) != 4 or zlib.crc32(kind + body) != struct.unpack(">I", crc)[0]:
            raise Uncertain("PNG : bloc tronqué ou somme de contrôle invalide.")
        chunks.append((kind, body))
        position += 12 + length
        if kind == b"IEND":
            break
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) != 13 or chunks[-1][0] != b"IEND":
        raise Uncertain("PNG : en-tête ou fin de fichier manquants.")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    if (color not in _PNG_CHANNELS or compression != 0 or filtering != 0 or interlace != 0
            or depth not in ((1, 2, 4, 8) if color in (0, 3) else (8,)) or not 0 < width * height <= MAX_PNG_PIXELS):
        raise Uncertain("PNG : format non pris en charge (8 bits, ou 1/2/4 bits en gris ou palette ; non entrelacé).")
    palette = next((body for kind, body in chunks if kind == b"PLTE"), None)
    transparency = next((body for kind, body in chunks if kind == b"tRNS"), None)
    if color == 3 and (palette is None or len(palette) % 3 or not palette):
        raise Uncertain("PNG : palette manquante ou invalide.")
    if depth < 8 and color == 0 and transparency:
        raise Uncertain("PNG : transparence d'un gris sous 8 bits non prise en charge.")
    channels = _PNG_CHANNELS[color]
    stride = (width * channels * depth + 7) // 8
    expected = (stride + 1) * height
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"), expected + 1)
    except zlib.error as error:
        raise Uncertain("PNG : données compressées invalides.") from error
    if len(raw) != expected or not inflater.eof:
        raise Uncertain("PNG : taille des données incohérente.")
    pixels = _unfilter(raw, stride, height, 1 if depth < 8 else channels)
    if depth < 8:
        pixels = _unpack_bits(pixels, width, height, depth)
        if color == 0:
            pixels = (np.frombuffer(pixels, dtype=np.uint8).astype(np.uint16) * 255 // ((1 << depth) - 1))
            return PixelSheet(width, height, 1, pixels.astype(np.uint8).tobytes())
    if color == 4:
        pixels = b"".join(bytes((g, g, g, a)) for g, a in zip(pixels[0::2], pixels[1::2], strict=True))
        return PixelSheet(width, height, 4, pixels)
    if color == 3:
        entries = len(palette) // 3
        alpha = (transparency or b"") + b"\xff" * max(0, entries - len(transparency or b""))
        if max(pixels) >= entries:
            raise Uncertain("PNG : indice de palette hors de la palette.")
        if transparency:
            out = b"".join(palette[i * 3:i * 3 + 3] + alpha[i:i + 1] for i in pixels)
            return PixelSheet(width, height, 4, out)
        return PixelSheet(width, height, 3, b"".join(palette[i * 3:i * 3 + 3] for i in pixels))
    return PixelSheet(width, height, channels, pixels)


def _unpack_bits(data, width, height, depth):
    """Valeurs de pixels de ``depth`` bits (1, 2 ou 4), octet par pixel ; les bits de bourrage de fin de ligne sont
    ignorés."""
    rows = np.frombuffer(data, dtype=np.uint8).reshape(height, -1)
    bits = np.unpackbits(rows, axis=1).reshape(height, -1, depth)[:, :width, :]
    weights = (1 << np.arange(depth - 1, -1, -1)).astype(np.uint8)
    return (bits * weights).sum(axis=2, dtype=np.uint8).tobytes()


def _unfilter(raw, stride, height, channels):
    out = bytearray()
    previous = bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind == 0:
            pass
        elif kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 255
        elif kind == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up_left = previous[i - channels] if i >= channels else 0
                estimate = left + previous[i] - up_left
                dl, du, dul = abs(estimate - left), abs(estimate - previous[i]), abs(estimate - up_left)
                predictor = left if dl <= du and dl <= dul else previous[i] if du <= dul else up_left
                line[i] = (line[i] + predictor) & 255
        else:
            raise Uncertain("PNG : filtre de ligne inconnu.")
        out += line
        previous = line
    return bytes(out)


def read_png(path, member=None):
    """Feuille de pixels d'un PNG du client, en lecture seule : fichier ``path``, ou entrée ``member`` de
    l'archive ``path`` (jar du client, pack de ressources). Aucun chemin n'est codé en dur : l'appelant le
    fournit. ``Uncertain`` si le fichier est absent, trop gros ou invalide."""
    try:
        if member is None:
            with open(path, "rb") as handle:
                data = handle.read(MAX_PNG_BYTES + 1)
        else:
            with zipfile.ZipFile(path, "r") as archive:
                if archive.getinfo(member).file_size > MAX_PNG_BYTES:
                    raise Uncertain("PNG : entrée d'archive anormalement volumineuse.")
                data = archive.read(member)
    except (OSError, KeyError, zipfile.BadZipFile) as error:
        raise Uncertain(f"PNG illisible : {type(error).__name__}.") from error
    if len(data) > MAX_PNG_BYTES:
        raise Uncertain("PNG : fichier anormalement volumineux.")
    return decode_png(data)


# --------------------------------------------------------------------------------------------------
# Fichier de langue du client (lot L5) : lecture seule, jamais écrit ni versionné.
# --------------------------------------------------------------------------------------------------

MAX_LANG_BYTES = 8 << 20  # un lang/*.json vanilla fait environ 0,5 Mo ; au-delà, on ne le tient pas pour tel
LANGUAGE_CODE = re.compile(r"[a-z]{2,3}_[a-z]{2,3}")
ASSET_HASH = re.compile(r"[0-9a-f]{40}")
LANG_MEMBER = "assets/minecraft/lang/{language}.json"  # entrée d'un jar ou d'un pack de ressources


def parse_lang(data):
    """Octets d'un ``lang/*.json`` -> ``dict[str, str]``. UTF-8 strict (BOM toléré) ; tout écart lève ``Uncertain``."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_LANG_BYTES:
        raise Uncertain("Fichier de langue : absent ou anormalement volumineux.")
    try:
        content = json.loads(bytes(data).decode("utf-8-sig"))
    except (ValueError, RecursionError) as error:
        raise Uncertain("Fichier de langue : JSON ou UTF-8 invalide.") from error
    if not isinstance(content, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                for k, v in content.items()):
        raise Uncertain("Fichier de langue : un objet JSON de chaînes est attendu.")
    return content


def read_lang(path, member=None):
    """Fichier de langue en lecture seule : fichier ``path``, ou entrée ``member`` de l'archive ``path`` (jar,
    pack de ressources). Aucun chemin n'est codé en dur. ``Uncertain`` si absent ou invalide."""
    try:
        if member is None:
            with open(path, "rb") as handle:
                data = handle.read(MAX_LANG_BYTES + 1)
        else:
            with zipfile.ZipFile(path, "r") as archive:
                if archive.getinfo(member).file_size > MAX_LANG_BYTES:
                    raise Uncertain("Fichier de langue : entrée d'archive anormalement volumineuse.")
                data = archive.read(member)
    except (OSError, KeyError, zipfile.BadZipFile) as error:
        raise Uncertain(f"Fichier de langue illisible : {type(error).__name__}.") from error
    return parse_lang(data)


def read_lang_from_assets(assets_dir, language, index_id=None):
    """Fichier de langue d'un dossier ``assets`` du lanceur (index puis ``objects/<2 premiers>/<hash>``).

    Les langues autres que ``en_us`` ne sont pas dans le jar : elles passent par l'index d'actifs. Le hash
    (SHA-1 de 40 hexadécimaux) est validé avant de former un chemin et le contenu est vérifié contre lui.
    Sans ``index_id``, l'index doit être unique dans ``indexes/``. Lecture seule.
    """
    if not isinstance(language, str) or not LANGUAGE_CODE.fullmatch(language):
        raise Uncertain("Langue invalide (code du type fr_fr attendu).")
    base = Path(assets_dir)
    if index_id is None:
        indexes = sorted((base / "indexes").glob("*.json")) if (base / "indexes").is_dir() else []
        if len(indexes) != 1:
            raise Uncertain("Index d'actifs : un identifiant est requis (aucun index ou plusieurs).")
        index_path = indexes[0]
    else:
        if not isinstance(index_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", index_id) or ".." in index_id:
            raise Uncertain("Identifiant d'index d'actifs invalide.")
        index_path = base / "indexes" / f"{index_id}.json"
    try:
        with open(index_path, "rb") as handle:
            index = json.loads(handle.read(MAX_LANG_BYTES + 1).decode("utf-8-sig"))
        entry = index["objects"][f"minecraft/lang/{language}.json"]["hash"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise Uncertain(f"Index d'actifs illisible ou langue absente : {type(error).__name__}.") from error
    if not isinstance(entry, str) or not ASSET_HASH.fullmatch(entry):
        raise Uncertain("Index d'actifs : hash invalide.")
    try:
        with open(base / "objects" / entry[:2] / entry, "rb") as handle:
            data = handle.read(MAX_LANG_BYTES + 1)
    except OSError as error:
        raise Uncertain(f"Fichier de langue illisible : {type(error).__name__}.") from error
    if hashlib.sha1(data).hexdigest() != entry:
        raise Uncertain("Fichier de langue : somme de contrôle différente de l'index.")
    return parse_lang(data)


def read_configured_lang(language, *, lang_path=None, lang_member=None, assets_dir=None, assets_index=None):
    """Fichier de langue du client d'après la configuration ``screen`` (lecture seule) : ``lang_path`` (+
    ``lang_member`` d'une archive), sinon le dossier d'actifs ``assets_dir`` (+ ``assets_index``) pour la ``language``
    d'``options.txt``. ``Uncertain`` si rien n'est configuré, ou si le fichier est absent ou invalide."""
    if lang_path is not None:
        return read_lang(lang_path, lang_member)
    if assets_dir is not None:
        return read_lang_from_assets(assets_dir, language, assets_index)
    raise Uncertain("Aucune source de langue configurée (screen.lang_path ou screen.assets_dir).")
