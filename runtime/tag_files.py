"""Lecture seule des tags de blocs et d'objets dans les jars du client et des mods (chantier « agir sur le monde »,
lot A), même source et mêmes bornes que ``recipe_files`` : jars ouverts comme des archives zip, jamais exécutés ni
écrits ; client d'abord, puis ``<jeu>/mods`` par nom ; ``replace: true`` remplace ce qui précède.

Les jars imbriqués, les datapacks (y compris ceux embarqués dans un jar) et les packs de ressources ne sont pas lus.
Un jar de mod illisible est ignoré ; le jar du client illisible, ou l'absence de tout tag de bloc, lève ``Uncertain``.
"""

import zipfile
from pathlib import Path

from runtime.client_files import (
    _ARCHIVE_ERRORS,
    MAX_MOD_JARS,
    MAX_RESOURCE_ENTRIES,
    detect_client_jar,
    locate_mods_dir,
)

from minecraftia.block_tools import MAX_TAG_BYTES, TagCollector, classify_tag_member
from minecraftia.state import Uncertain

MAX_TAG_TOTAL_BYTES = 64 << 20  # octets de tags décompressés au total


class _Budget(Uncertain):
    """Borne d'octets atteinte : les jars suivants ne sont pas lus."""


def _read_jar(path, collector, budget):
    """Ajoute à ``collector`` les tags de ``path`` ; renvoie les octets lus."""
    read = 0
    with zipfile.ZipFile(path, "r") as archive:
        if len(archive.NameToInfo) > MAX_RESOURCE_ENTRIES:
            raise Uncertain("archive : trop d'entrées")
        for name in sorted(archive.NameToInfo):
            info = archive.NameToInfo[name]
            if info.is_dir() or classify_tag_member(name) is None:
                continue
            if info.file_size > MAX_TAG_BYTES:
                collector.skipped["too_large"] = collector.skipped.get("too_large", 0) + 1
                continue
            with archive.open(info) as handle:
                data = handle.read(MAX_TAG_BYTES + 1)  # la taille annoncée n'est jamais crue
            read += len(data)
            if read > budget:
                raise _Budget("borne de taille atteinte")
            collector.add_member(name, data)
    return read


def _mod_jars(instance_dir):
    folder = locate_mods_dir(instance_dir)
    if folder is None:
        return []
    try:
        return sorted((e for e in folder.iterdir() if e.name.lower().endswith(".jar")), key=lambda e: e.name)
    except OSError:
        return []


def read_block_tags(client_jar, instance_dir=None):
    """``BlockTags`` du jar du client (``None`` pour ne lire que les mods) et des jars de ``<jeu>/mods``
    (``locate_mods_dir(instance_dir)``). ``sources`` : noms de fichiers des jars lus. ``Uncertain`` si le jar du
    client est illisible ou si aucun tag de bloc n'a été lu."""
    collector, sources, total, mods = TagCollector(), [], 0, 0
    jars = ([Path(client_jar)] if client_jar is not None else []) + _mod_jars(instance_dir)
    for index, path in enumerate(jars):
        is_client = client_jar is not None and index == 0
        if not is_client:
            if mods >= MAX_MOD_JARS:
                break
            mods += 1
        try:
            if not path.is_file():
                if is_client:
                    raise Uncertain("jar du client introuvable")
                continue
            total += _read_jar(path, collector, MAX_TAG_TOTAL_BYTES - total)
        except _Budget:
            break
        except Uncertain:
            if is_client:
                raise
            continue
        except (*_ARCHIVE_ERRORS, RecursionError) as error:
            if is_client:
                raise Uncertain(f"jar du client illisible : {type(error).__name__}") from error
            continue
        sources.append(path.name[:80])
    tags = collector.build(sources)
    if not tags.blocks:
        raise Uncertain("aucun tag de bloc lisible dans les jars")
    return tags


_CACHE: dict = {}


def _signature(paths):
    out = []
    for path in paths:
        try:
            stat = Path(path).stat()
        except OSError:
            out.append((str(path), None, None))
            continue
        out.append((str(path), stat.st_size, stat.st_mtime_ns))
    return tuple(out)


def cached(instance_dir=None, version=None, *, client_jar=None):
    """``BlockTags`` lu une fois par session : le jar du client est détecté (``detect_client_jar``) sauf si
    ``client_jar`` est donné ; relecture seulement si l'un des jars a changé (taille ou date). Client introuvable :
    ``Uncertain``."""
    if client_jar is None:
        client_jar = detect_client_jar(instance_dir, version)
    key = (str(instance_dir), _signature([client_jar, *_mod_jars(instance_dir)]))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = read_block_tags(client_jar, instance_dir)
    return _CACHE[key]


def clear_cache():
    _CACHE.clear()
