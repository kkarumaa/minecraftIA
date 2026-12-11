"""Build the telemetry mod for the installed FTB 1.20.1/47.4.16 client, offline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

PROJECT = Path(__file__).resolve().parent
MC = "1.20.1-20230612.114412"
FORGE = "1.20.1-47.4.16"


def build(cache, jdk):
    libraries = cache / "libraries"
    versions = cache / "versions"
    java = jdk / "bin/java.exe"
    javac = jdk / "bin/javac.exe"
    def command(*args, **kwargs):
        subprocess.run([str(x) for x in args], check=True, **kwargs)

    def checked(path, expected, algorithm="sha1"):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, algorithm).hexdigest() != expected.lower():
                raise ValueError(f"Empreinte inattendue pour {path.name}.")
        return path

    refs = json.loads((versions / f"1.20.1-forge-47.4.16/1.20.1-forge-47.4.16-data-cache.json").read_text())
    main = checked(libraries / f"net/minecraft/client/{MC}/client-{MC}-srg.jar", refs["MC_SRG"])
    patched = checked(libraries / f"net/minecraftforge/forge/{FORGE}/forge-{FORGE}-client.jar", refs["PATCHED"])
    moj = checked(main.with_name(f"client-{MC}-mappings.txt"), refs["MOJMAPS"])
    srg = checked(libraries / f"de/oceanlabs/mcp/mcp_config/{MC}/mcp_config-{MC}-mappings-merged.txt",
                  refs["MERGED_MAPPINGS"])
    fart = checked(libraries / "net/minecraftforge/ForgeAutoRenamingTool/0.1.22/ForgeAutoRenamingTool-0.1.22-all.jar",
                   "c459a06a0ff995c31335100c84fb018f12b392bb0574b5cf9e448b10f7cb3679", "sha256")
    utils = checked(libraries / "net/minecraftforge/srgutils/0.5.6/srgutils-0.5.6.jar",
                    "1aaf0178677961242c52e101c1ba8e1ee96dad054295e20eb15b98f4e6fe2e3d", "sha256")
    installer = patched.with_name(f"forge-{FORGE}-installer.jar")
    checked(installer, installer.with_suffix(".jar.sha1").read_text().strip())
    with ZipFile(installer) as archive:
        manifest = json.loads(archive.read("install_profile.json"))
    classpath = []
    for lib in manifest["libraries"]:
        if lib["name"].endswith((f":{FORGE}", f":{FORGE}:universal")):
            artifact = lib["downloads"]["artifact"]
            classpath.append(checked(libraries / artifact["path"], artifact["sha1"]))
    for version in ("1.20.1-forge-47.4.16", "1.20.1"):
        manifest = json.loads((versions / version / f"{version}.json").read_text())
        for library in manifest["libraries"]:
            artifact = library.get("downloads", {}).get("artifact")
            if artifact and "natives-" not in artifact["path"]:
                path = libraries / artifact["path"]
                if path.exists() and path not in classpath:
                    classpath.append(checked(path, artifact["sha1"]))
    output = PROJECT / "build/libs/minecraftia-telemetry-0.1.0.jar"
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=PROJECT / "build") as directory:
        work = Path(directory)
        mapping = work / "official-srg.tsrg"
        command(java, "-cp", utils, PROJECT / "tools/ComposeMappings.java", moj, srg, mapping)
        merged = work / "game.jar"
        with ZipFile(merged, "w", ZIP_DEFLATED) as out, ZipFile(main) as base, ZipFile(patched) as patch:
            patches = set(patch.namelist())
            for archive in (base, patch):
                for name in archive.namelist():
                    if name.endswith(".class") and (archive is patch or name not in patches):
                        out.writestr(name, archive.read(name))
        named = work / "named.jar"
        def remap(source, dest, *extra):
            command(java, "-jar", fart, "--map", mapping, "--input", source, "--output", dest,
                    "--threads", "4", *extra, "--log", work / "remap.log", stdout=subprocess.DEVNULL)
        remap(merged, named, "--reverse")
        classes = work / "classes"
        classes.mkdir()
        command(javac, "--release", "17", "-proc:none", "-encoding", "UTF-8", "-d", classes, "-cp",
                os.pathsep.join(map(str, (named, *classpath))), *(PROJECT / "src/main/java").rglob("*.java"))
        dev = work / "telemetry.jar"
        with ZipFile(dev, "w", ZIP_DEFLATED) as archive:
            for root in (classes, PROJECT / "src/main/resources"):
                for path in root.rglob("*"):
                    if path.is_file():
                        archive.write(path, path.relative_to(root))
        remapped = work / "telemetry-srg.jar"
        remap(dev, remapped, "--lib", named, *(arg for jar in classpath for arg in ("--lib", jar)))
        os.replace(remapped, output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ftb-bin", type=Path, required=True)
    parser.add_argument("--jdk", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.ftb_bin.resolve(), args.jdk.resolve()))
