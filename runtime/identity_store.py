"""Cache des gabarits d'identification (lot ID2, section 6.3 de docs/identification-objets.md).

Le cache est un fichier JSON local ``identity-<clé>.json``, dans un dossier ignoré par git (``reports/screen``) que
l'appelant fournit ; il n'est **jamais** écrit dans l'instance du joueur ni dans une source de ressources. La clé
(``cache_key``) mêle l'algorithme, l'empreinte des sources (taille et date des archives, fichiers des dossiers de
pack) et la clé d'identité du client : un changement de l'un d'eux donne un autre fichier. Un fichier illisible,
d'un autre format ou d'une autre clé est **rejeté** (``None`` + ``Problem``), jamais utilisé ni réparé : l'appelant
reconstruit. L'écriture est atomique, comme ``runtime/icon_store.py``.
"""

import base64
import contextlib
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import numpy as np

from minecraftia.screen_observation import Problem
from minecraftia.screen_templates import ITEM_ID, TEXELS, TINTED_ITEMS, ItemModel, ModelStatus, TemplateSet
from minecraftia.state import Uncertain

CACHE_FORMAT = 1
ALGORITHM = "templates-3"  # à changer quand la construction des gabarits change
MAX_CACHE_BYTES = 64 << 20
MAX_ITEMS = 100_000
KEEP_FILES = 8  # anciens caches conservés (une clé par échelle et par état des sources)
KEY = re.compile(r"[0-9a-f]{16}")
TEXEL_BYTES = TEXELS * TEXELS * 4


def cache_key(sources_signature, identity):
    """Clé (16 hexadécimaux) du cache : algorithme, empreinte des sources et clé d'identité."""
    text = json.dumps([ALGORITHM, str(sources_signature), str(identity)], separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def cache_path(directory, key):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Uncertain("Clé de cache invalide.")
    return Path(directory) / f"identity-{key}.json"


def is_inside(path, folder):
    """Vrai si ``path`` est ``folder`` ou s'y trouve (chemins résolus, insensible à la casse sous Windows)."""
    try:
        child = os.path.normcase(os.path.realpath(path))
        parent = os.path.normcase(os.path.realpath(folder))
        return os.path.commonpath([parent, child]) == parent
    except (OSError, ValueError):
        return False


def to_dict(templates, key):
    return {"format": CACHE_FORMAT, "algorithm": ALGORITHM, "key": key, "items": list(templates.items),
            "texels": base64.b64encode(templates.texels.tobytes()).decode("ascii"),
            "skipped": {item: [model.status.value, model.texture, model.detail]
                        for item, model in sorted(templates.skipped.items())},
            "tinted": {item: base64.b64encode(np.stack(layers).tobytes()).decode("ascii")
                       for item, layers in sorted(templates.tinted.items())}}


def from_dict(data, key):
    """Lecture stricte : structure, format, algorithme, clé et valeurs exacts, sinon ``Uncertain``."""
    keys = {"format", "algorithm", "key", "items", "texels", "skipped", "tinted"}
    if not isinstance(data, dict) or set(data) != keys:
        raise Uncertain("cache des gabarits : structure inattendue")
    if (type(data["format"]) is not int or data["format"] != CACHE_FORMAT or data["algorithm"] != ALGORITHM
            or data["key"] != key):
        raise Uncertain("cache des gabarits : format, algorithme ou clé différents")
    items, skipped, encoded = data["items"], data["skipped"], data["texels"]
    if (not isinstance(items, list) or len(items) > MAX_ITEMS or not isinstance(skipped, dict)
            or len(skipped) > MAX_ITEMS or not isinstance(encoded, str)
            or any(not isinstance(item, str) or not ITEM_ID.fullmatch(item) for item in items)):
        raise Uncertain("cache des gabarits : entrées de type inattendu")
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as error:
        raise Uncertain("cache des gabarits : gabarits illisibles") from error
    if len(raw) != len(items) * TEXEL_BYTES:
        raise Uncertain("cache des gabarits : taille des gabarits incohérente")
    models = {}
    for item, entry in skipped.items():
        if (not isinstance(item, str) or not ITEM_ID.fullmatch(item) or not isinstance(entry, list)
                or len(entry) != 3 or not isinstance(entry[0], str) or not isinstance(entry[2], str)
                or not (entry[1] is None or isinstance(entry[1], str))):
            raise Uncertain("cache des gabarits : objet non couvert invalide")
        try:
            status = ModelStatus(entry[0])
        except ValueError as error:
            raise Uncertain("cache des gabarits : motif inconnu") from error
        models[item] = ItemModel(item, status, entry[1], entry[2])
    if set(items) & set(models):
        raise Uncertain("cache des gabarits : objet à la fois couvert et non couvert")
    texels = np.frombuffer(raw, dtype=np.uint8).reshape(len(items), TEXELS, TEXELS, 4)
    return TemplateSet(items, texels, models, _tinted(data["tinted"], models))


def _tinted(entries, models):
    """``{objet: (liquide, bouteille)}`` du cache, lu aussi strictement que les gabarits."""
    if not isinstance(entries, dict) or not set(entries) <= set(TINTED_ITEMS) & set(models):
        raise Uncertain("cache des gabarits : objets teintés inattendus")
    found = {}
    for item, encoded in entries.items():
        try:
            raw = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, AttributeError) as error:
            raise Uncertain("cache des gabarits : objet teinté illisible") from error
        if len(raw) != 2 * TEXEL_BYTES:
            raise Uncertain("cache des gabarits : taille d'un objet teinté incohérente")
        found[item] = np.frombuffer(raw, dtype=np.uint8).reshape(2, TEXELS, TEXELS, 4)
    return found


def load_templates(path, key):
    """``(gabarits, problèmes)`` : le cache s'il correspond à ``key`` ; ``(None, ())`` s'il n'existe pas (normal) ;
    ``(None, (Problem,))`` s'il est illisible, tronqué ou d'une autre version : l'appelant le reconstruit."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_CACHE_BYTES + 1)
    except FileNotFoundError:
        return None, ()
    except OSError as error:
        return None, (Problem("unreadable", "identity.cache", type(error).__name__),)
    try:
        if len(data) > MAX_CACHE_BYTES:
            raise Uncertain("cache des gabarits anormalement volumineux")
        return from_dict(json.loads(data.decode("utf-8")), key), ()
    except (ValueError, RecursionError, Uncertain) as error:  # Uncertain est un ValueError
        return None, (Problem("unreadable", "identity.cache", str(error) or type(error).__name__),)


def save_templates(path, key, templates):
    """Écrit le cache de façon atomique ; l'ancien fichier reste intact si l'écriture échoue. Conserve les
    ``KEEP_FILES`` caches les plus récents du dossier (les autres, devenus inutiles, sont supprimés)."""
    if not isinstance(templates, TemplateSet):
        raise Uncertain("Gabarits invalides.")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(to_dict(templates, key), sort_keys=True, separators=(",", ":"), allow_nan=False)
    descriptor, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    _prune(target)
    return target


def _prune(current):
    with contextlib.suppress(OSError):
        others = [p for p in current.parent.glob("identity-*.json") if p != current and p.is_file()]
        others.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for stale in others[max(0, KEEP_FILES - 1):]:
            with contextlib.suppress(OSError):
                stale.unlink()
