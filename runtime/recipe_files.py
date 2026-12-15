"""Lecture seule des recettes et des tags d'objets dans les jars du client et des mods (lot E8.1, D1).

Les jars sont ouverts comme des archives zip : jamais exécutés ni écrits, aucun code de mod chargé, aucun fichier de
compte lu. Le jar du client vient en premier, puis les jars de ``<jeu>/mods`` par nom ; à identifiant égal, la
première recette l'emporte (voir ``minecraftia.recipes``). Les jars imbriqués (``META-INF/jarjar``), les datapacks du
monde et les packs de ressources ne sont pas lus.

Bornes (comme les autres lectures de ``client_files``) : ``MAX_RESOURCE_ENTRIES`` entrées par archive,
``MAX_MOD_JARS`` jars de mods, ``MAX_RECIPE_BYTES`` octets décompressés au total, ``recipes.MAX_DOCUMENT_BYTES`` par
document. Un jar illisible est ignoré et signalé, jamais un échec global. Le livre est gardé en mémoire (``cached``)
pour la session : il n'est relu que si un jar a changé (taille ou date).
"""

import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from runtime.client_files import (
    _ARCHIVE_ERRORS,
    MAX_MOD_JARS,
    MAX_RESOURCE_ENTRIES,
    _jar_label,
    detect_client_jar,
    locate_mods_dir,
)

from minecraftia.recipes import MAX_DOCUMENT_BYTES, RecipeBook, classify_member
from minecraftia.screen_observation import Problem
from minecraftia.state import Uncertain

MAX_RECIPE_BYTES = 256 << 20  # octets de recettes et de tags décompressés au total


class _Budget(Uncertain):
    """Borne d'octets atteinte : les jars suivants ne sont pas lus."""


@dataclass(frozen=True)
class RecipeFiles:
    """``book`` : ``RecipeBook`` ; ``problems`` : ``Problem`` (jar ignoré, borne atteinte ; noms de fichier
    seulement) ; ``status`` : comptes (``jars`` examinés, ``with_recipes``, ``bytes``, ``seconds``)."""

    book: RecipeBook
    problems: tuple = ()
    status: dict | None = None


def _read_jar(path, book, budget):
    """Ajoute à ``book`` les recettes et tags de ``path`` ; renvoie les octets lus. ``budget`` : octets encore
    permis."""
    read = 0
    with zipfile.ZipFile(path, "r") as archive:
        if len(archive.NameToInfo) > MAX_RESOURCE_ENTRIES:
            raise Uncertain("archive : trop d'entrées")
        for name in sorted(archive.NameToInfo):
            info = archive.NameToInfo[name]
            if info.is_dir() or classify_member(name) is None:
                continue
            if info.file_size > MAX_DOCUMENT_BYTES:
                book.skip_member(name, "too_large")  # taille annoncée excessive : rien n'est lu
                continue
            with archive.open(info) as handle:
                data = handle.read(MAX_DOCUMENT_BYTES + 1)  # la taille annoncée n'est jamais crue
            read += len(data)
            if read > budget:
                raise _Budget("borne de taille atteinte")
            book.add_member(name, data)
    return read


def read_recipe_files(client_jar, instance_dir=None):
    """Lit les recettes et tags du jar du client (``client_jar`` : chemin, ou ``None`` pour ne lire que les mods) et
    des jars de ``<jeu>/mods`` (``locate_mods_dir(instance_dir)``, absent pour une instance vanilla)."""
    started = time.perf_counter()
    book, problems = RecipeBook(), []
    sources = []
    if client_jar is not None:
        sources.append(Path(client_jar))
    folder = locate_mods_dir(instance_dir)
    if folder is not None:
        try:
            sources.extend(sorted((e for e in folder.iterdir() if e.name.lower().endswith(".jar")),
                                  key=lambda e: e.name))
        except OSError as error:
            problems.append(Problem("unreadable", "recipes", f"dossier mods illisible : {type(error).__name__}"))
    jars, with_recipes, total = 0, 0, 0
    for index, path in enumerate(sources):
        is_mod = client_jar is None or index > 0
        if is_mod and jars - (client_jar is not None) >= MAX_MOD_JARS:
            problems.append(Problem("masked", "recipes", f"plus de {MAX_MOD_JARS} jars : les suivants sont ignorés"))
            break
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        jars += 1
        before = len(book.recipes) + len(book.tags)
        try:
            total += _read_jar(path, book, MAX_RECIPE_BYTES - total)
        except _Budget:
            problems.append(Problem("masked", "recipes", "borne de taille atteinte : jars suivants ignorés"))
            break
        except _ARCHIVE_ERRORS as error:
            problems.append(Problem("unreadable", "recipes", f"jar ignoré {_jar_label(path)} : {type(error).__name__}"))
            continue
        except RecursionError:
            problems.append(Problem("unreadable", "recipes", f"jar ignoré {_jar_label(path)} : RecursionError"))
            continue
        if len(book.recipes) + len(book.tags) > before:
            with_recipes += 1
    status = {"jars": jars, "with_recipes": with_recipes, "bytes": total,
              "seconds": round(time.perf_counter() - started, 3)}
    return RecipeFiles(book, tuple(problems), status)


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
    """``RecipeFiles`` lu une fois par session : le jar du client est détecté (``detect_client_jar``) sauf si
    ``client_jar`` est donné ; une nouvelle lecture n'a lieu que si l'un des jars a changé. Un client introuvable
    lève ``Uncertain`` (``detect_client_jar``)."""
    if client_jar is None:
        client_jar = detect_client_jar(instance_dir, version)
    folder = locate_mods_dir(instance_dir)
    mods = []
    if folder is not None:
        try:
            mods = sorted((e for e in folder.iterdir() if e.name.lower().endswith(".jar")), key=lambda e: e.name)
        except OSError:
            mods = []
    key = (str(instance_dir), _signature([client_jar, *mods]))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = read_recipe_files(client_jar, instance_dir)
    return _CACHE[key]


def clear_cache():
    _CACHE.clear()

