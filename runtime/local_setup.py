"""Windows host discovery and explicit provisioning of a local inference profile."""

import csv
import ctypes
import json
import math
import os
import platform
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from minecraftia.inference import PROMPT_DIGEST, InferenceError, make_agent, read_profiles
from minecraftia.qualification import qualify_primitives
from minecraftia.state import Config

ROOT = Path(__file__).resolve().parents[1]
GIB = 1024**3
PROFILE_REQUIREMENTS = {
    "cpu": ("qwen2.5:1.5b", "cpu", 4096, 3, 0),
    "gpu-limite": ("qwen3.5:4b", "gpu_limited", 4096, 4, 5),
    "gpu-standard": ("qwen3.5:9b", "gpu_large", 4096, 5, 9),
    "gpu-plus": ("gemma4:12b", "gpu_large", 8192, 6, 13),
}


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                *((name, ctypes.c_uint64) for name in (
                    "total_physical", "available_physical", "total_page_file", "available_page_file",
                    "total_virtual", "available_virtual", "available_extended_virtual",
                ))]


def _windows_memory():
    if os.name != "nt":
        return None
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        return None
    return {"total_bytes": memory.total_physical, "free_bytes": memory.available_physical}


def _nvidia_gpus():
    command = shutil.which("nvidia-smi")
    if command is None:
        return []
    try:
        result = subprocess.run(
            [command, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            check=True, capture_output=True, text=True, errors="replace", timeout=5,
        )
        return [{"name": name.strip(), "total_bytes": int(total) * 1024**2,
                 "free_bytes": int(free) * 1024**2, "source": "nvidia-smi"}
                for name, total, free in csv.reader(result.stdout.splitlines())]
    except (ValueError, OSError, subprocess.SubprocessError):
        return []


def _storage():
    models = os.environ.get("OLLAMA_MODELS")
    root = Path(models).expanduser().resolve() if models else Path.home() / ".ollama" / "models"
    location = next((path for path in (root, *root.parents) if path.exists()), None)
    if location is None:
        return None
    try:
        usage = shutil.disk_usage(location)
    except OSError:
        return None
    return {"total_bytes": usage.total, "free_bytes": usage.free,
            "basis": "shell_ollama_models" if models else "ollama_default_location_estimate"}


def host_resources():
    """Return observed resources; an unavailable measurement stays unknown."""
    return {"os": platform.system(), "architecture": platform.machine(), "cpu": platform.processor(),
            "logical_cpus": os.cpu_count(), "python": platform.python_version(),
            "ram": _windows_memory(), "gpus": _nvidia_gpus(), "model_storage": _storage()}


def recommend_profile(resources, profiles, minecraft_ram_gib, minecraft_vram_gib):
    """Estimate a conservative starting profile from free resources at detection."""
    ram = resources.get("ram")
    free_ram = ram["free_bytes"] / GIB - minecraft_ram_gib if ram is not None else None
    gpus = resources.get("gpus", [])
    free_vram = max(gpu["free_bytes"] for gpu in gpus) / GIB - minecraft_vram_gib if gpus else None
    fitting = []
    if free_ram is not None:
        for name, (model, hardware, context, ram_needed, vram_needed) in PROFILE_REQUIREMENTS.items():
            spec = profiles.get(name)
            if (isinstance(spec, dict) and spec.get("engine") == "ollama"
                    and (spec.get("model"), spec.get("hardware"), spec.get("context_tokens"))
                    == (model, hardware, context)
                    and free_ram >= ram_needed
                    and (not vram_needed or free_vram is not None and free_vram >= vram_needed)):
                fitting.append(name)
    # Prefer the standard model when it fits. The plus profile is available
    # explicitly for a player who prefers to allocate more VRAM.
    selected = next((name for name in ("gpu-standard", "gpu-limite", "cpu", "gpu-plus") if name in fitting), None)
    return {"profile": selected, "basis": "estimate",
            "minecraft_reserve_ram_gib": minecraft_ram_gib, "minecraft_reserve_vram_gib": minecraft_vram_gib,
            "inference_free_ram_gib": None if free_ram is None else round(max(0, free_ram), 2),
            "inference_free_vram_gib": None if free_vram is None else round(max(0, free_vram), 2),
            "estimated_profiles": fitting}


def _write_profile(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def setup_local(profiles, output, *, profile=None, confirm=False, pull=False, trials=2,
                minecraft_ram_gib=8.0, minecraft_vram_gib=4.0, stop_requested=lambda: False):
    """Preview a selection, or provision and save a measured profile when confirmed."""
    if not all(type(reserve) in (float, int) and math.isfinite(reserve) and reserve >= 0
               for reserve in (minecraft_ram_gib, minecraft_vram_gib)):
        raise InferenceError("Les réserves pour Minecraft doivent être finies et positives ou nulles.")
    if type(trials) is not int or not 1 <= trials <= 10:
        raise InferenceError("La qualification locale exige entre 1 et 10 essais par cas.")
    if pull and not confirm:
        raise InferenceError("Le téléchargement du modèle exige --confirm.")
    profile_path, output_path = Path(profiles), Path(output)
    data = read_profiles(profile_path)
    choices = data["profiles"]
    resources = host_resources()
    recommendation = recommend_profile(resources, choices, minecraft_ram_gib, minecraft_vram_gib)
    selection = profile or recommendation["profile"]
    if profile is not None and not isinstance(choices.get(profile), dict):
        raise InferenceError("Le profil demandé est absent du fichier de sélection.")
    result = {"status": "preview", "resources": resources, "recommendation": recommendation,
              "selected_profile": selection,
              "available_profiles": {name: entry.get("model") for name, entry in choices.items()
                                     if isinstance(entry, dict)}}
    if not confirm:
        return result
    if selection is None:
        raise InferenceError("Aucun profil estimé compatible. Indiquer un profil avec --profile.")
    if stop_requested():
        raise InferenceError("Arrêt demandé avant la qualification locale.")
    agent = make_agent(choices[selection], selection)
    if not all(callable(getattr(agent, method, None)) for method in (
        "installed_model", "loaded_model", "operational_settings",
    )):
        raise InferenceError("Ce moteur ne prend pas en charge l’installation et la qualification locale.")
    identity = agent.installed_model(pull=pull)
    initial_model = agent.loaded_model()
    probes = qualify_primitives(Config.load(ROOT / "config.example.json"), agent, trials, stop_requested)
    loaded = agent.loaded_model()
    if not probes["valid_structured_responses"]:
        reason = probes["rows"][0].get("reason") or "réponse non exploitable"
        raise InferenceError(f"Aucune réponse structurée vérifiée ({reason}).")
    if agent.installed_model() != identity:
        raise InferenceError("Les poids ou le moteur ont changé pendant la qualification.")
    settings = agent.operational_settings()
    evidence = {"version": 1, "measured_at": datetime.now(UTC).isoformat(),
                "prompt_digest": PROMPT_DIGEST,
                "settings": settings, "identity": identity, "resources": resources,
                "minecraft_reservation": recommendation,
                "loaded_before_first_probe": initial_model is not None, "placement": loaded,
                "probes": probes}
    choices[selection] = {**choices[selection], **settings, "qualification": evidence}
    _write_profile(output_path, {**data, "default_profile": selection})
    qualified_agent = make_agent(choices[selection], selection)
    return {**result, "status": "configured", "config": str(output_path),
            "profile": qualified_agent.profile_report()}
