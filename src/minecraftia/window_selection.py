"""Sélection pure de la fenêtre du client Minecraft, indépendante du titre.

Les candidats sont des dictionnaires issus de l'énumération Win32 (``runtime/``) :
``hwnd``, ``pid``, ``title``, ``class_name``, ``executable``. Aucun appel système ici.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

DEFAULT_PROCESSES = ("javaw.exe", "java.exe")
DEFAULT_CLASSES = ("GLFW30",)
MAX_LISTED = 20


class WindowSelectionError(RuntimeError):
    """Aucune fenêtre unique : le message liste les candidats et indique comment choisir."""


class WindowConfigError(ValueError):
    """Clé facultative ``window`` de la configuration invalide."""


@dataclass(frozen=True)
class WindowCriteria:
    processes: tuple = DEFAULT_PROCESSES
    classes: tuple = DEFAULT_CLASSES
    title_pattern: str | None = None
    configured: bool = False

    def title_matches(self, title):
        return self.title_pattern is None or re.search(self.title_pattern, title) is not None

    def describe(self):
        return {"processes": list(self.processes), "classes": list(self.classes),
                "title_pattern": self.title_pattern, "source": "configuration" if self.configured else "défaut"}


def _names(value, key):
    if (not isinstance(value, list) or not value or len(value) > 32
            or any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in value)):
        raise WindowConfigError(f"window.{key} doit être une liste non vide de textes.")
    return tuple(item.strip() for item in value)


def parse_window_criteria(data):
    """Valide la clé facultative ``window`` ; ``None`` donne les critères par défaut."""
    if data is None:
        return WindowCriteria()
    if not isinstance(data, dict) or set(data) - {"processes", "classes", "title_pattern"}:
        raise WindowConfigError("window : clés admises processes, classes et title_pattern.")
    processes = _names(data["processes"], "processes") if "processes" in data else DEFAULT_PROCESSES
    classes = _names(data["classes"], "classes") if "classes" in data else DEFAULT_CLASSES
    pattern = data.get("title_pattern")
    if pattern is not None:
        if not isinstance(pattern, str) or not pattern or len(pattern) > 256:
            raise WindowConfigError("window.title_pattern doit être une expression régulière non vide.")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise WindowConfigError(f"window.title_pattern invalide : {exc}") from exc
    return WindowCriteria(tuple(processes), tuple(classes), pattern, True)


def load_window_criteria(path):
    """Lit uniquement la clé ``window`` d'un fichier de configuration (sans valider la zone)."""
    if path is None:
        return WindowCriteria()
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise WindowConfigError("Configuration JSON invalide.")
    return parse_window_criteria(data.get("window"))


def process_name(executable):
    return PureWindowsPath(executable).name.lower() if executable else ""


def classify(candidates, criteria):
    """Sépare les fenêtres en (correspondantes, non vérifiables, rejetées)."""
    processes = {name.lower() for name in criteria.processes}
    classes = {name.lower() for name in criteria.classes}
    matched, unverifiable, rejected = [], [], []
    for item in candidates:
        if item["class_name"].lower() not in classes or not criteria.title_matches(item["title"]):
            rejected.append(item)
        elif not item["executable"]:
            unverifiable.append(item)
        elif process_name(item["executable"]) in processes:
            matched.append(item)
        else:
            rejected.append(item)
    return matched, unverifiable, rejected


def _line(item):
    exe = process_name(item["executable"]) or "inaccessible"
    return (f"hwnd={item['hwnd']} pid={item['pid']} processus={exe} "
            f"classe={item['class_name']!r} titre={item['title']!r}")


def _guidance(criteria):
    return ("Choisissez la fenêtre avec --hwnd <hwnd> (valeurs de la commande status) ou précisez la clé facultative "
            "« window » (processes, classes, title_pattern) de la configuration passée avec --config. "
            f"Critères appliqués ({criteria.describe()['source']}) : processus {list(criteria.processes)}, "
            f"classes {list(criteria.classes)}, motif de titre {criteria.title_pattern!r}.")


def select_window(candidates, criteria=None, hwnd=None):
    """Priorité : ``hwnd`` explicite, puis critères configurés, puis critères par défaut.

    Ne choisit jamais arbitrairement : 0 ou plusieurs correspondances lèvent une erreur détaillée.
    """
    criteria = criteria or WindowCriteria()
    if hwnd is not None:
        for item in candidates:
            if item["hwnd"] == hwnd:
                return item
        listing = "\n".join("  " + _line(item) for item in candidates[:MAX_LISTED]) or "  (aucune)"
        raise WindowSelectionError(f"Le hwnd {hwnd} n'est pas une fenêtre visible de premier niveau. "
                                   f"Fenêtres visibles :\n{listing}")
    matched, unverifiable, rejected = classify(candidates, criteria)
    if len(matched) == 1:
        return matched[0]
    if matched:
        listing = "\n".join("  " + _line(item) for item in matched)
        raise WindowSelectionError(f"{len(matched)} fenêtres correspondent aux critères : refus de choisir.\n"
                                   f"{listing}\n{_guidance(criteria)}")
    lines = ["Aucune fenêtre Minecraft ne correspond aux critères."]
    if unverifiable:
        lines.append("Fenêtres de la bonne classe dont l'exécutable est inaccessible (non vérifiables) :")
        lines += ["  " + _line(item) for item in unverifiable]
    near = [item for item in rejected if process_name(item["executable"]) in {n.lower() for n in criteria.processes}
            or item["class_name"].lower() in {n.lower() for n in criteria.classes}]
    if near:
        lines.append("Fenêtres proches (processus ou classe attendus, autre critère non satisfait) :")
        lines += ["  " + _line(item) for item in near[:MAX_LISTED]]
    lines.append(f"{len(rejected) - len(near)} autres fenêtres visibles ignorées (ni processus ni classe attendus) ; "
                 "si le client est un autre processus, adaptez la clé « window ».")
    lines.append(_guidance(criteria))
    raise WindowSelectionError("\n".join(lines))
