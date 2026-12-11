"""Prepare a fresh Direwolf20 1.17.1 qualification instance from the FTB file cache."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4


def stage(source, destination, jar):
    source, destination = source.resolve(), destination.resolve()
    if (destination.exists() or destination.is_relative_to(source)
            or destination.parent != source.parent):
        raise ValueError("Choisir un nouveau répertoire frère de l’instance FTB.")
    manifest_path = source / ".ftbapp/version.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    profile = json.loads((source / "instance.json").read_text(encoding="utf-8-sig"))
    if ((manifest["parent"], manifest["id"], profile["id"], profile["versionId"], profile["modLoader"])
            != (119, 100646, 119, 100646, "1.20.1-forge-47.4.16")):
        raise ValueError("Cette préparation cible Direwolf20 1.17.1 et Forge 47.4.16.")
    cache = source.parent / ".localCache"
    session = str(uuid4())
    with TemporaryDirectory(dir=destination.parent) as temp:
        fresh = Path(temp) / "instance"
        fresh.mkdir()
        for item in manifest["files"]:
            if item["serveronly"]:
                continue
            relative = Path(item["path"]) / item["name"]
            if (not relative.parts or relative.parts[0] not in
                    {"config", "mods", "defaultconfigs", "kubejs", "scripts", "default-server.properties"}
                    or relative.is_absolute() or ".." in relative.parts or ":" in str(relative)):
                raise ValueError(f"Chemin inattendu dans le manifeste: {relative}.")
            digest = item["sha1"]
            if not re.fullmatch("[0-9a-f]{40}", digest):
                raise ValueError("Empreinte FTB invalide.")
            path = cache / digest[:2] / digest
            if not path.is_file():
                path = source / relative
            with path.open("rb") as stream:
                data = stream.read()
            if hashlib.sha256(data).hexdigest() != item["hashes"]["sha256"]:
                raise ValueError(f"Fichier d’origine introuvable pour {relative}.")
            output = fresh / relative
            output.parent.mkdir(exist_ok=True, parents=True)
            with output.open("xb") as stream:
                stream.write(data)
        info = fresh / ".ftbapp"
        info.mkdir()
        shutil.copyfile(manifest_path, info / "version.json")
        for name in ("version_mods.json", "logo"):
            path = source / ".ftbapp" / name
            if path.is_file():
                shutil.copyfile(path, info / name)
        (info / "modifications.json").write_text('{"overrides":[]}', encoding="utf-8")
        # Launcher descriptors and defaults only. No account data, command line
        # overrides, local player options, worlds, or user-added mods.
        keep = ("id", "versionId", "version", "mcVersion", "modLoader", "minMemory", "recMemory",
                "embeddedJre", "releaseChannel", "packType")
        settings = {key: profile[key] for key in keep}
        settings.update(uuid=session, name="MinecraftIA Qualification", memory=settings["recMemory"],
                        width=1280, height=720, fullscreen=False, installComplete=True, locked=False,
                        isModified=True, hasInstMods=True, jvmArgs="", shellArgs="", programArgs="")
        (fresh / "instance.json").write_text(json.dumps(settings), encoding="utf-8")
        (fresh / "options.txt").write_text("key_key.attack:key.keyboard.unknown\nrawMouseInput:false\n"
                                           "pauseOnLostFocus:false\n", encoding="utf-8")
        shutil.copyfile(jar, fresh / "mods" / jar.name)
        fresh.rename(destination)
    return {"instance": str(destination), "uuid": session, "pack_version": "1.17.1",
            "launch_uri": f"ftb://instance/start?uuid={session}"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--jar", type=Path, default=Path(__file__).parent / "build/libs/minecraftia-telemetry-0.1.0.jar")
    args = parser.parse_args()
    print(json.dumps(stage(args.source, args.destination, args.jar)))
