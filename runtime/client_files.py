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
from collections.abc import Mapping
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from minecraftia.screen_icons import LANG_KEY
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


# --------------------------------------------------------------------------------------------------
# Sources de ressources du client (lot ID2) : jar, zip de pack ou dossier de pack, en lecture seule.
# --------------------------------------------------------------------------------------------------

MAX_RESOURCE_BYTES = 16 << 20  # un fichier de ressource d'objet fait quelques Ko ; au-delà, on ne le tient pas pour tel
MAX_RESOURCE_ENTRIES = 200_000  # entrées d'une archive ou fichiers d'un dossier de pack
MAX_RESOURCE_SOURCES = 17  # packs listés + le jar du client
RESOURCE_SEGMENT = re.compile(r"[a-z0-9_.\-]+")  # emplacements de ressources : minuscules, chiffres, ``_.-``


def safe_resource_path(path):
    """``path`` s'il désigne une ressource relative sûre (segments ``[a-z0-9_.-]+`` séparés par ``/``), sinon
    ``None`` : chemin absolu, lecteur (``C:``), séparateur ``\\``, segment vide, ``.`` ou ``..``, octet nul."""
    if not isinstance(path, str) or not 0 < len(path) <= 512:
        return None
    if any(part in ("", ".", "..") or not RESOURCE_SEGMENT.fullmatch(part) for part in path.split("/")):
        return None
    return path


class ResourceSource:
    """Jar, zip de pack ou dossier de pack du client, ouvert **en lecture seule** (aucune écriture, aucune extraction).

    ``read(chemin)`` rend les octets du fichier ``assets/...`` ou ``None`` s'il est absent, refusé (chemin hors de la
    source) ou illisible ; les refus et les erreurs de lecture sont comptés (``refused``, ``errors``) pour que
    l'appelant les signale. ``Uncertain`` à l'ouverture si la source est introuvable, tronquée ou illisible.
    """

    def __init__(self, path, *, max_bytes=MAX_RESOURCE_BYTES):
        if type(max_bytes) is not int or max_bytes < 1:
            raise Uncertain("Source de ressources : taille maximale invalide.")
        self.max_bytes, self.errors, self.refused = max_bytes, 0, 0
        self._archive, self._root = None, None
        location = Path(path)
        try:
            if location.is_dir():
                self.kind = "dir"
                self._root = os.path.normcase(os.path.realpath(location))
            elif location.is_file():
                self.kind = "zip"
                self._archive = zipfile.ZipFile(location, "r")
                if len(self._archive.NameToInfo) > MAX_RESOURCE_ENTRIES:
                    self.close()
                    raise Uncertain("Source de ressources : archive anormalement volumineuse.")
            else:
                raise Uncertain("Source de ressources introuvable.")
        except (OSError, zipfile.BadZipFile, ValueError, EOFError, zlib.error, NotImplementedError) as error:
            if isinstance(error, Uncertain):
                raise
            self.close()
            raise Uncertain(f"Source de ressources illisible ou tronquée : {type(error).__name__}.") from error

    def close(self):
        archive, self._archive = self._archive, None
        if archive is not None:
            archive.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read(self, path):
        member = safe_resource_path(path)
        if member is None:
            self.refused += 1
            return None
        try:
            return self._read_archive(member) if self.kind == "zip" else self._read_dir(member)
        except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError, ValueError):
            self.errors += 1  # taille excessive, somme de contrôle, chiffrement, fichier tronqué
            return None

    def _read_archive(self, member):
        if self._archive is None:
            raise ValueError("source fermée")
        info = self._archive.NameToInfo.get(member)
        if info is None or info.is_dir():
            return None
        if info.file_size > self.max_bytes:
            raise ValueError("ressource anormalement volumineuse")
        with self._archive.open(info) as handle:
            data = handle.read(self.max_bytes + 1)  # la taille annoncée peut mentir : on borne la lecture
        if len(data) > self.max_bytes:
            raise ValueError("ressource anormalement volumineuse")
        return data

    def _read_dir(self, member):
        target = os.path.normcase(os.path.realpath(os.path.join(self._root, *member.split("/"))))
        try:
            inside = os.path.commonpath([self._root, target]) == self._root
        except ValueError:  # autre lecteur
            inside = False
        if not inside:  # lien symbolique ou jonction qui sort du pack
            self.refused += 1
            return None
        if not os.path.isfile(target):
            return None
        if os.path.getsize(target) > self.max_bytes:
            raise ValueError("ressource anormalement volumineuse")
        with open(target, "rb") as handle:
            data = handle.read(self.max_bytes + 1)
        if len(data) > self.max_bytes:
            raise ValueError("ressource anormalement volumineuse")
        return data

    def paths(self):
        """Chemins ``assets/...`` des fichiers de la source (tri stable), bornés par ``MAX_RESOURCE_ENTRIES``."""
        if self.kind == "zip":
            names = [name for name in self._archive.NameToInfo if name.startswith("assets/") and not name.endswith("/")]
        else:
            names = []
            base = os.path.join(self._root, "assets")
            for folder, _dirs, files in os.walk(base, followlinks=False):
                relative = os.path.relpath(folder, self._root).replace(os.sep, "/")
                names.extend(f"{relative}/{name}" for name in files)
                if len(names) > MAX_RESOURCE_ENTRIES:
                    raise Uncertain("Source de ressources : dossier anormalement volumineux.")
        return tuple(sorted(names))


def resource_signature(path):
    """Empreinte d'une source **sans l'ouvrir** : taille et date d'une archive, ou (chemin relatif, taille, date) de
    chaque fichier d'un dossier de pack (sous ``assets/`` et ``pack.mcmeta``). Sert à invalider le cache des gabarits
    quand les fichiers changent. ``Uncertain`` si la source est introuvable."""
    location = Path(path)
    try:
        if location.is_file():
            stat = location.stat()
            return f"file:{stat.st_size}:{stat.st_mtime_ns}"
        if not location.is_dir():
            raise Uncertain("Source de ressources introuvable.")
        entries = []
        candidates = [os.path.join(location, "pack.mcmeta")]
        for folder, _dirs, files in os.walk(os.path.join(location, "assets"), followlinks=False):
            candidates.extend(os.path.join(folder, name) for name in files)
            if len(candidates) > MAX_RESOURCE_ENTRIES:
                raise Uncertain("Source de ressources : dossier anormalement volumineux.")
        for candidate in candidates:
            try:
                stat = os.stat(candidate)
            except FileNotFoundError:
                continue
            entries.append((os.path.relpath(candidate, location).replace(os.sep, "/"), stat.st_size, stat.st_mtime_ns))
    except OSError as error:
        raise Uncertain(f"Source de ressources illisible : {type(error).__name__}.") from error
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(",", ":")).encode("utf-8"))
    return f"dir:{digest.hexdigest()}"


def resource_paths(client_jar, resource_sources):
    """Chemins des sources dans l'ordre de **priorité décroissante** : les packs ``resource_sources`` (le premier qui
    fournit un chemin l'emporte), puis ``client_jar`` en dernier. ``Uncertain`` si une liste est incohérente."""
    packs = tuple(resource_sources or ())
    if (any(not isinstance(p, (str, os.PathLike)) or not str(p) for p in packs)
            or (client_jar is not None and (not isinstance(client_jar, (str, os.PathLike)) or not str(client_jar)))):
        raise Uncertain("Sources de ressources : chemins invalides.")
    paths = [*packs, *([client_jar] if client_jar is not None else [])]
    if not paths or len(paths) > MAX_RESOURCE_SOURCES:
        raise Uncertain("Sources de ressources : entre 1 et 17 sources attendues.")
    return tuple(paths)


def resource_stack_signature(client_jar, resource_sources):
    """Empreinte ordonnée de toutes les sources (voir ``resource_signature``) ; les chemins n'y entrent pas."""
    parts = [resource_signature(path) for path in resource_paths(client_jar, resource_sources)]
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode("utf-8")).hexdigest()


class ResourceStack:
    """Sources ordonnées par priorité décroissante : ``read`` rend le fichier de la première qui le fournit (le jar du
    client est donc en dernier). Lecture seule ; ``close`` ferme les archives."""

    def __init__(self, sources):
        self.sources = tuple(sources)

    def read(self, path):
        for source in self.sources:
            data = source.read(path)
            if data is not None:
                return data
        return None

    def paths(self):
        found = set()
        for source in self.sources:
            found.update(source.paths())
            if len(found) > MAX_RESOURCE_ENTRIES:
                raise Uncertain("Sources de ressources : trop de fichiers.")
        return tuple(sorted(found))

    @property
    def errors(self):
        return sum(source.errors for source in self.sources)

    @property
    def refused(self):
        return sum(source.refused for source in self.sources)

    def close(self):
        for source in self.sources:
            source.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def open_resource_stack(client_jar, resource_sources, *, max_bytes=MAX_RESOURCE_BYTES):
    """``(pile, problèmes)``. Si une source est introuvable, tronquée ou illisible, la pile **entière** est refusée
    (``None``) avec un ``Problem`` explicite : une source manquante pourrait masquer ou remplacer des textures, donc
    l'identification par gabarits reste désactivée plutôt que d'être tentée sur une pile incomplète. Aucun chemin
    n'entre dans les ``Problem`` (seulement le rang de la source)."""
    try:
        paths = resource_paths(client_jar, resource_sources)
    except Uncertain as error:
        return None, (Problem("unreadable", "identity.sources", str(error)),)
    opened, problems = [], []
    for rank, path in enumerate(paths):
        label = "client_jar" if client_jar is not None and rank == len(paths) - 1 else f"resource_sources[{rank}]"
        try:
            opened.append(ResourceSource(path, max_bytes=max_bytes))
        except Uncertain as error:
            problems.append(Problem("unreadable", "identity.sources", f"{label} : {error}"))
    if problems:
        for source in opened:
            source.close()
        return None, tuple(problems)
    return ResourceStack(opened), ()


# --------------------------------------------------------------------------------------------------
# Noms d'objets des mods installés (identification par infobulle) : jars de ``mods/`` lus en lecture seule.
# Aucun code de mod n'est chargé ni exécuté : seuls les fichiers de langue JSON sont extraits des archives.
# --------------------------------------------------------------------------------------------------

MAX_MOD_JARS = 4096  # jars examinés dans ``mods/`` ; les suivants sont ignorés et signalés
MAX_MOD_LANG_TOTAL = 128 << 20  # octets de langue décompressés au total ; au-delà, les jars suivants sont ignorés
MAX_MOD_NAMES = MAX_RESOURCE_ENTRIES  # noms retenus au total (même borne que les autres ressources)
MOD_NAMESPACE = re.compile(r"[a-z0-9_-]+")  # même alphabet que ``LANG_KEY`` (espace de noms d'un identifiant)
_ARCHIVE_ERRORS = (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, zlib.error, NotImplementedError,
                   RuntimeError, ValueError, KeyError, OverflowError, Uncertain)


@dataclass(frozen=True)
class ModNames:
    """Noms d'objets des mods : ``tables`` = un mapping ``clé de langue -> nom`` par jar (clés ``item.<espace>.<nom>``
    et ``block.<espace>.<nom>`` de l'espace du jar uniquement), ``problems`` = ``Problem`` (jar ignoré, borne atteinte,
    sans chemin : nom de fichier seulement), ``status`` = comptes pour le contexte."""

    tables: tuple = ()
    problems: tuple = ()
    status: Mapping = None


def locate_mods_dir(instance_dir):
    """Dossier ``mods`` du jeu : celui du dossier de ``options.txt`` s'il existe, sinon le premier sous-dossier
    usuel de l'instance qui en contient un ; ``None`` pour une instance sans mods (vanilla)."""
    if not instance_dir:
        return None
    base = Path(instance_dir)
    options = locate_options(instance_dir)
    candidates = ([options.parent] if options is not None else []) + [base / sub if sub else base
                                                                     for sub in GAME_SUBDIRS]
    for folder in candidates:
        try:
            if (folder / "mods").is_dir():
                return folder / "mods"
        except OSError:
            continue
    return None


def _jar_label(path):
    name = re.sub(r"[^A-Za-z0-9._+ ()\-]", "?", path.name)
    return name[:80]


def _read_jar_names(path, language):
    """``(mapping filtré, octets lus)`` des fichiers ``assets/<espace>/lang/<langue>.json`` d'un jar. Seules les
    clés d'objets et de blocs de l'espace qui porte le fichier sont gardées (jamais ``minecraft``)."""
    member = re.compile(r"assets/(" + MOD_NAMESPACE.pattern + r")/lang/" + re.escape(language) + r"\.json")
    table, read = {}, 0
    with zipfile.ZipFile(path, "r") as archive:
        if len(archive.NameToInfo) > MAX_RESOURCE_ENTRIES:
            raise Uncertain("archive : trop d'entrées")
        for name, info in sorted(archive.NameToInfo.items()):
            found = member.fullmatch(name)
            if not found or found.group(1) == "minecraft" or info.is_dir():
                continue
            if info.file_size > MAX_LANG_BYTES:
                raise Uncertain("fichier de langue anormalement volumineux")
            with archive.open(info) as handle:
                data = handle.read(MAX_LANG_BYTES + 1)  # la taille annoncée n'est jamais crue
            read += len(data)
            namespace = found.group(1)
            for key, value in parse_lang(data).items():
                match = LANG_KEY.fullmatch(key)
                if match and match.group(2) == namespace and "%" not in value:
                    table[key] = value
    return table, read


def read_mod_names(instance_dir, language):
    """Noms d'objets des mods de ``<jeu>/mods`` pour la ``language`` active, en lecture seule (jars ouverts comme des
    archives zip, jamais exécutés ni écrits). Un jar illisible, trop gros ou sans fichier de langue est ignoré
    (signalé s'il est illisible) : jamais d'échec global. Formats ``.lang`` anciens non couverts. Sans dossier
    ``mods`` : ``None`` (instance vanilla, rien à signaler)."""
    folder = locate_mods_dir(instance_dir)
    if folder is None:
        return None
    if not isinstance(language, str) or not LANGUAGE_CODE.fullmatch(language):
        return ModNames(problems=(Problem("masked", "mods.names", "langue invalide : noms des mods non lus"),),
                        status={"jars": 0, "with_lang": 0, "names": 0})
    problems, tables, jars, with_lang, names, total = [], [], 0, 0, 0, 0
    try:
        entries = sorted((entry for entry in folder.iterdir() if entry.name.lower().endswith(".jar")),
                         key=lambda entry: entry.name)
    except OSError as error:
        detail = f"dossier mods illisible : {type(error).__name__}"
        return ModNames(problems=(Problem("unreadable", "mods.names", detail),),
                        status={"jars": 0, "with_lang": 0, "names": 0})
    for entry in entries:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        if jars >= MAX_MOD_JARS:
            problems.append(Problem("masked", "mods.names", f"plus de {MAX_MOD_JARS} jars : les suivants sont ignorés"))
            break
        jars += 1
        try:
            table, read = _read_jar_names(entry, language)
        except _ARCHIVE_ERRORS as error:
            problems.append(Problem("unreadable", "mods.names",
                                    f"jar ignoré {_jar_label(entry)} : {type(error).__name__}"))
            continue
        except RecursionError:
            problems.append(Problem("unreadable", "mods.names", f"jar ignoré {_jar_label(entry)} : RecursionError"))
            continue
        total += read
        if total > MAX_MOD_LANG_TOTAL or names + len(table) > MAX_MOD_NAMES:
            problems.append(Problem("masked", "mods.names", "borne de taille atteinte : jars suivants ignorés"))
            break
        if table:
            with_lang += 1
            names += len(table)
            tables.append(table)
    return ModNames(tuple(tables), tuple(problems), {"jars": jars, "with_lang": with_lang, "names": names})


# --------------------------------------------------------------------------------------------------
# Détection des chemins du client (lot ID5) : dossiers de l'instance et du lanceur, jamais la ligne de commande
# du processus (elle contient le jeton d'accès) ni un fichier de compte. Lecture seule.
# --------------------------------------------------------------------------------------------------

MAX_ANCESTORS = 4  # dossiers parents de l'instance examinés (l'instance elle-même en plus)
# Sous-dossiers d'un lanceur qui contiennent ``versions``, ``libraries`` ou ``assets`` (ni lanceur ni modpack précis).
LAUNCHER_SUBDIRS = ("", "bin", ".minecraft", "minecraft")
VERSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+\-]{0,63}")  # un identifiant de version n'est jamais un chemin
ASSET_INDEX_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
MAX_METADATA_BYTES = 8 << 20
MAX_JAR_VERSION_BYTES = 64 << 10
FONT_MEMBER = "assets/minecraft/textures/font/ascii.png"
# Seuls ces fichiers de métadonnées sont ouverts, et seules ces clés en sont lues : la version de Minecraft.
# (Aucun fichier de compte ou de jeton : ``launcher_accounts*.json``, ``accounts*.json``… ne figure jamais ici.)
METADATA_FILES = ("instance.json", "mmc-pack.json", "minecraftinstance.json")


@dataclass(frozen=True)
class DetectedPaths:
    """Résultat de ``detect_client_paths`` : ce qui a été trouvé et les ``Problem`` de ce qui ne l'a pas été (sans
    chemin absolu : les emplacements sont écrits relativement au dossier d'instance, ``<instance>/../bin/...``)."""

    version: str | None = None
    client_jar: Path | None = None
    assets_dir: Path | None = None
    assets_index: str | None = None
    problems: tuple = ()


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def _label(depth, sub):
    return "/".join(["<instance>", *([".."] * depth), *([sub] if sub else [])])


def _search_roots(instance_dir, max_ancestors):
    """``[(dossier, étiquette relative à l'instance)]`` : l'instance, ses ancêtres (profondeur bornée) et leurs
    sous-dossiers usuels de lanceur, existants, sans doublon (même dossier réel), dans l'ordre de proximité."""
    base = Path(os.path.abspath(instance_dir))
    roots, seen = [], set()
    for depth, folder in enumerate([base, *list(base.parents)[:max_ancestors]]):
        for sub in LAUNCHER_SUBDIRS:
            candidate = folder / sub if sub else folder
            try:
                real = _norm(candidate)
                if real in seen or not candidate.is_dir():
                    continue
            except OSError:
                continue
            seen.add(real)
            roots.append((candidate, _label(depth, sub)))
    return roots


def _read_json(path, limit=MAX_METADATA_BYTES):
    """Objet JSON d'un petit fichier de métadonnées, ou ``None`` (absent, trop gros, illisible). Lecture seule."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            return None
        value = json.loads(data.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _metadata_versions(instance_dir):
    """Versions de Minecraft déclarées par les métadonnées d'instance (liste blanche de fichiers et de clés), dans
    le dossier d'instance et son parent immédiat (``.minecraft`` d'une instance de lanceur)."""
    base = Path(os.path.abspath(instance_dir))
    found = []
    for folder in (base, base.parent):
        info = _read_json(folder / "instance.json")
        if info is not None:
            found.append(info.get("mcVersion"))
        info = _read_json(folder / "mmc-pack.json")
        if info is not None and isinstance(info.get("components"), list):
            found.extend(item.get("version") for item in info["components"]
                         if isinstance(item, dict) and item.get("uid") == "net.minecraft")
        info = _read_json(folder / "minecraftinstance.json")
        if info is not None:
            found.append(info.get("gameVersion"))
    return {value for value in found if isinstance(value, str) and VERSION_ID.fullmatch(value)}


def resolve_client_version(instance_dir, version=None):
    """Version de Minecraft : celle qui est configurée, sinon celle des métadonnées d'instance si elles s'accordent.
    ``Uncertain`` si elle est invalide, inconnue ou si les métadonnées se contredisent (jamais supposée)."""
    if version is not None:
        if not isinstance(version, str) or not VERSION_ID.fullmatch(version):
            raise Uncertain("Version de Minecraft invalide.")
        return version
    if not instance_dir:
        raise Uncertain("Version de Minecraft inconnue : indiquer screen.version.")
    versions = _metadata_versions(instance_dir)
    if len(versions) != 1:
        raise Uncertain("Version de Minecraft inconnue ou ambiguë dans les métadonnées de l'instance "
                        + (f"({', '.join(sorted(versions))}) " if versions else "") + ": indiquer screen.version.")
    return next(iter(versions))


def _jar_version(path):
    """Identifiant de version du ``version.json`` interne d'un jar, ou ``None``."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            info = archive.NameToInfo.get("version.json")
            if info is None or info.file_size > MAX_JAR_VERSION_BYTES:
                return None
            data = archive.read(info)
        content = json.loads(data.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError, zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError):
        return None
    value = content.get("id") if isinstance(content, dict) else None
    return value if isinstance(value, str) else None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _failure(what, version, found, rejected):
    lines = [f"{what} {version} : "]
    if found:
        lines.append("plusieurs candidats différents (" + ", ".join(label for _p, label in found)
                     + "), configurer le bon explicitement.")
    else:
        lines.append("aucun candidat valide.")
    if rejected:
        lines.append(" Refusés : " + ", ".join(f"{label} ({why})" for label, why in rejected) + ".")
    return Uncertain("".join(lines))


def detect_client_jar(instance_dir, version=None, *, max_ancestors=MAX_ANCESTORS):
    """Jar du client de la ``version`` (configurée, sinon lue dans les métadonnées), cherché dans l'instance, ses
    ancêtres et les sous-dossiers usuels de lanceur : ``versions/<v>/<v>.jar`` et
    ``libraries/com/mojang/minecraft/<v>/minecraft-<v>-client.jar``. Un jar n'est retenu que si son ``version.json``
    interne donne exactement cette version. ``Path`` unique ; ``Uncertain`` (candidats listés, chemins relatifs à
    l'instance) si aucun ou plusieurs candidats différents (des copies identiques comptent pour un seul)."""
    version = resolve_client_version(instance_dir, version)
    layouts = (f"versions/{version}/{version}.jar",
               f"libraries/com/mojang/minecraft/{version}/minecraft-{version}-client.jar")
    valid, rejected, seen = [], [], set()
    for root, label in _search_roots(instance_dir, max_ancestors):
        for relative in layouts:
            path = root / relative
            try:
                if not path.is_file() or _norm(path) in seen:
                    continue
                seen.add(_norm(path))
            except OSError:
                continue
            where = f"{label}/{relative}"
            actual = _jar_version(path)
            if actual == version:
                valid.append((path, where))
            else:
                rejected.append((where, "version interne " + (actual if actual and VERSION_ID.fullmatch(actual)
                                                              else "illisible ou absente")))
    distinct, hashes = [], set()
    for path, where in valid:
        try:
            key = (path.stat().st_size, _sha256(path))
        except OSError:
            rejected.append((where, "illisible"))
            continue
        if key not in hashes:
            hashes.add(key)
            distinct.append((path, where))
    if len(distinct) != 1:
        raise _failure("Jar du client", version, distinct, rejected)
    return distinct[0][0]


def detect_assets(instance_dir, version=None, *, max_ancestors=MAX_ANCESTORS):
    """``(dossier d'actifs, identifiant d'index)`` du lanceur : l'identifiant vient du ``versions/<v>/<v>.json``
    (clés ``assetIndex.id`` ou ``assets`` seulement), le dossier est celui qui porte ``assets/indexes/<id>.json``.
    ``Uncertain`` si l'identifiant est inconnu ou ambigu, ou si aucun ou plusieurs dossiers conviennent."""
    version = resolve_client_version(instance_dir, version)
    roots = _search_roots(instance_dir, max_ancestors)
    ids = set()
    for root, _label_text in roots:
        content = _read_json(root / "versions" / version / f"{version}.json")
        if content is None or content.get("id") != version:
            continue
        index = content.get("assetIndex")
        value = index.get("id") if isinstance(index, dict) else content.get("assets")
        if isinstance(value, str) and ASSET_INDEX_ID.fullmatch(value):
            ids.add(value)
    if len(ids) != 1:
        raise Uncertain(f"Index d'actifs de {version} : identifiant "
                        + ("ambigu (" + ", ".join(sorted(ids)) + ")" if ids else "introuvable (versions/<v>/<v>.json)")
                        + ", configurer screen.assets_dir et screen.assets_index.")
    index_id = next(iter(ids))
    found, seen = [], set()
    for root, label in roots:
        folder = root / "assets"
        try:
            if (folder / "indexes" / f"{index_id}.json").is_file() and _norm(folder) not in seen:
                seen.add(_norm(folder))
                found.append((folder, f"{label}/assets"))
        except OSError:
            continue
    if len(found) != 1:
        raise _failure(f"Dossier d'actifs (index {index_id}) de", version, found if found else [], [])
    return found[0][0], index_id


def detect_client_paths(instance_dir, version=None, *, want_jar=True, want_assets=True, max_ancestors=MAX_ANCESTORS):
    """Détection groupée, sans exception : ``DetectedPaths`` dont ``problems`` décrit chaque échec (``Problem`` de
    champ ``client.jar``, ``client.assets`` ou ``client.version``, sans chemin absolu). Lecture seule ; ne lit jamais
    la ligne de commande d'un processus ni un fichier de compte."""
    try:
        version = resolve_client_version(instance_dir, version)
    except Uncertain as error:
        return DetectedPaths(problems=(Problem("masked", "client.version", str(error)),))
    jar = assets = index = None
    problems = []
    if want_jar:
        try:
            jar = detect_client_jar(instance_dir, version, max_ancestors=max_ancestors)
        except Uncertain as error:
            problems.append(Problem("masked", "client.jar", str(error)))
    if want_assets:
        try:
            assets, index = detect_assets(instance_dir, version, max_ancestors=max_ancestors)
        except Uncertain as error:
            problems.append(Problem("masked", "client.assets", str(error)))
    return DetectedPaths(version, jar, assets, index, tuple(problems))
