"""MinecraftIA Windows entry point for observation and guarded actions."""

import argparse
import json
import multiprocessing
import os
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from runtime.minecraft_control import STOP_FILE, ControlError, Windows, run_action

from minecraftia.session import session
from minecraftia.state import Config
from minecraftia.window_selection import load_window_criteria


def structured(args):
    config = Config.load(args.config)
    if getattr(args, "qualified_trial", None) is not None:
        from runtime.forge_control import bound_control

        binding = bound_control(config, args.telemetry, args.session_id, args.hwnd, receipt=args.qualified_trial)
    elif args.telemetry:
        from runtime.forge_observation import ForgeObserver

        binding = nullcontext(ForgeObserver(args.telemetry, session_id=args.session_id))
    else:
        from minecraftia.simulation import make_simulation

        binding = nullcontext(make_simulation(config, args.scenario, stop_requested=STOP_FILE.exists))
    with binding as backend:
        return serve_backend(args, config, backend)


def serve_backend(args, config, backend):
    from minecraftia.engine import VERSION, Engine

    engine = Engine(config, backend)
    if args.command == "demo":
        from minecraftia.simulation import run_mission

        mission = json.loads(args.mission.read_text(encoding="utf-8-sig"))
        return {"version": VERSION, "result": run_mission(engine, mission)}
    if args.command == "mcp":
        from minecraftia.mcp import serve
    else:
        from minecraftia.protocol import serve

    agent = None
    if args.agent_config:
        from minecraftia.inference import load_agent

        agent = load_agent(args.agent_config, args.profile)
    if args.world is None:
        return serve(engine, sys.stdin, sys.stdout, agent)

    from minecraftia.manager import ManagedSession
    from minecraftia.memory import WorldMemory

    source = "forge" if args.telemetry else "simulation"
    managed = ManagedSession(engine, WorldMemory(args.memory or ROOT / "reports" / "worlds.sqlite3"),
                             args.world, source, agent)
    serve(engine, sys.stdin, sys.stdout, agent, managed)


def observe_screen_config(args):
    """Clé ``screen`` de la configuration, vérifiée avant tout accès aux fenêtres (aucun effet de bord)."""
    from minecraftia.state import load_screen_config

    if not 0 <= args.wait <= 30:
        raise ValueError("Utiliser --wait entre 0 et 30.")
    screen = load_screen_config(args.config)
    if screen is None or screen.instance_dir is None:
        raise ValueError("La configuration doit porter la clé « screen » avec au moins instance_dir (voir le README).")
    return screen


def observe_screen(args, screen, desktop, target, *, build=None, make_api=None, make_layout=None, sleep=time.sleep,
                   clock=time.monotonic):
    """Une observation par écran en **lecture seule** : capture de la fenêtre choisie, lecture, rapport.

    Aucune entrée clavier ou souris n'est envoyée (pas de ``parker``), rien n'est écrit dans l'instance du jeu
    (``options.txt``, police et langue sont lus). Le jeu doit déjà être au premier plan. Les dépendances de plateforme
    se remplacent pour les tests : ``build`` (``build_screen_observer``), ``make_api`` (``DesktopApi``) et
    ``make_layout`` (disposition clavier Windows).
    """
    from minecraftia.engine import MAX_AGE, VERSION
    from minecraftia.screen_observation import ScreenUncertain, jsonable

    if build is None:
        from runtime.screen_observer import build_screen_observer as build
    if make_api is None:
        from runtime.screen_source import DesktopApi as make_api
    if make_layout is None:
        def make_layout(hwnd):
            from runtime.client_files import WindowsKeyboardLayout

            try:
                return WindowsKeyboardLayout(hwnd)
            except OSError:
                return None
    hwnd = target["hwnd"]
    print(f"Placez Minecraft au premier plan dans les {args.wait:g} secondes.", file=sys.stderr)
    sleep(args.wait)
    from minecraftia.state import load_require_day

    observer = build(hwnd, screen=screen, api=make_api(desktop), layout=make_layout(hwnd),
                     calibration_dir=ROOT / "reports" / "screen", require_day=load_require_day(args.config))
    read = observer.observe_report()
    try:
        read.observation.to_engine(now=clock(), max_age=MAX_AGE)
        verdict = {"accepted": True}
    except ScreenUncertain as error:
        verdict = {"accepted": False, "code": error.code, "message": str(error)}
    context = observer.context()
    return {
        "version": VERSION, "hwnd": hwnd, "read_only": True, "inputs_sent": 0,
        "report": jsonable(read.observation), "engine": verdict,
        "capabilities": {"mode": context["mode"], "available": context["available"], "removed": context["removed"]},
        "needs_parking": read.needs_parking, "context": context,
    }


def screen_session_command(args, *, desktop=None, build=None, session=None, make_layout=None, reports=None):
    """Session interactive d'opérateur par écran (E6.4) : lecture et entrées Windows seulement, armée par saisie
    explicite, hors des commandes ``json``/``mcp``. Les dépendances de plateforme se remplacent pour les tests."""
    from runtime.screen_control import SESSION_QUALIFIED, build_screen_control, screen_session

    from minecraftia.state import load_screen_config

    screen = load_screen_config(args.config)
    if screen is None or screen.instance_dir is None:
        raise ValueError("La configuration doit porter la clé « screen » avec au moins instance_dir (voir le README).")
    config = Config.load(args.config)
    desktop = Windows() if desktop is None else desktop
    build = build_screen_control if build is None else build
    session = screen_session if session is None else session
    if make_layout is None:
        def make_layout(hwnd):
            from runtime.client_files import WindowsKeyboardLayout

            try:
                return WindowsKeyboardLayout(hwnd)
            except OSError:
                return None
    reports = ROOT / "reports" if reports is None else Path(reports)
    trace_dir = getattr(args, "trace_dir", None)
    if trace_dir is not None:  # validé avant toute construction ; liens et jonctions résolus
        trace_dir = Path(os.path.normpath(Path(trace_dir).absolute())).resolve()
        allowed = [Path(os.path.normpath(Path(folder).absolute())).resolve() for folder in (reports, ROOT / "captures")]
        if not any(trace_dir != folder and trace_dir.is_relative_to(folder) for folder in allowed):
            raise ValueError("--trace-dir doit désigner un sous-dossier de reports/ ou de captures/.")
    target = desktop.choose(args.hwnd, load_window_criteria(args.config))
    hwnd = target["hwnd"]
    control = build(hwnd, desktop=desktop, target=target, screen=screen, layout=make_layout(hwnd),
                    calibration_dir=reports / "screen", aim_path=reports / "screen" / "aim.json",
                    qualified=SESSION_QUALIFIED, start=False, require_day=config.require_day)
    if trace_dir is not None:
        control.trace_dir = trace_dir
    with control:  # verrou d'entrées unique de la session et moniteur de relâchement
        return session(control, config, reports=reports, hwnd=hwnd, focus=args.focus)


def memory_query(args):
    from minecraftia.memory import WorldMemory

    if not args.memory.is_file():
        raise ValueError("Le fichier de mémoire n’existe pas.")
    return {"facts": WorldMemory(args.memory).query(
        f"{args.backend}.{args.world}", args.dimension, kind=args.kind, session_id=args.session_id,
        max_age=args.max_age, limit=args.limit, history=args.history,
    )}


def benchmark(args):
    from minecraftia.engine import VERSION
    from minecraftia.inference import load_agent
    from minecraftia.qualification import PROFILES, ReferencePolicy, qualification_config, qualify_once

    config = qualification_config(Config.load(ROOT / "config.example.json"))
    reference = qualify_once(config, ReferencePolicy(), args.max_decisions, STOP_FILE.exists)
    if reference["statut"] != "reussie" and not args.reference_only:
        raise ValueError(f"Référence déterministe indisponible ({reference['statut']}).")
    models = []
    if not args.reference_only:
        for profile in args.profile or PROFILES:
            agent = load_agent(args.agent_config, profile)
            runs = []
            models.append({"profil": profile, "modele": agent.model, "essais": runs})
            for attempt in range(1, args.trials + 1):
                run = qualify_once(config, agent, args.max_decisions, STOP_FILE.exists)
                runs.append(run)
                print(f"{agent.model} essai {attempt}/{args.trials} {run['statut']} "
                      f"{run['decisions']} decisions {run['secondes_totales']:.1f} s",
                      file=sys.stderr, flush=True)
                if run["statut"] == "arrete":
                    return {"version": VERSION, "reference": reference, "modeles": models}
    return {"version": VERSION, "reference": reference, "modeles": models}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("--config", type=Path, help="Clé facultative « window » pour les critères de fenêtre.")
    for name in ("stop", "reset-stop"):
        commands.add_parser(name)
    capture = commands.add_parser("capture")
    capture.add_argument("--config", type=Path, help="Clé facultative « window » pour les critères de fenêtre.")
    capture.add_argument("--hwnd", type=int)
    capture.add_argument("--focus", action="store_true")
    capture.add_argument("--capture", type=Path, required=True)
    capture.add_argument("--max-width", type=int, default=7680)
    capture.add_argument("--wait", type=float, default=5)
    observe = commands.add_parser("observe", help="Lire l’écran du jeu sans aucune entrée (lecture seule).")
    observe.add_argument("--config", type=Path, required=True,
                         help="Configuration avec la clé « screen » (et, facultative, « window »).")
    observe.add_argument("--hwnd", type=int)
    observe.add_argument("--wait", type=float, default=5)
    screen_session = commands.add_parser(
        "screen-session", help="Session interactive d’opérateur par écran, armée par saisie explicite (essais en jeu).")
    screen_session.add_argument("--config", type=Path, required=True,
                                help="Configuration avec la clé « screen » (et, facultative, « window »).")
    screen_session.add_argument("--hwnd", type=int)
    screen_session.add_argument("--focus", action="store_true",
                                help="Donner le premier plan au jeu avant chaque commande (aucune entrée de jeu).")
    screen_session.add_argument("--trace-dir", type=Path,
                                help="Dossier sous reports/ ou captures/ où écrire en PNG les trames d’un refus de "
                                     "stationnement après pose (aucune trace sans cette option).")
    guarded = commands.add_parser("session")
    guarded.add_argument("--hwnd", type=int)
    guarded.add_argument("--config", type=Path, required=True)
    guarded.add_argument("--resume", action="store_true")
    qualification = commands.add_parser("benchmark", help="Comparer les modèles sur la mission simulée.")
    qualification.add_argument("--agent-config", type=Path, default=ROOT / "config.qualification.example.json")
    qualification.add_argument("--profile", action="append")
    qualification.add_argument("--trials", type=int, default=3)
    qualification.add_argument("--max-decisions", type=int, default=48)
    qualification.add_argument("--reference-only", action="store_true")
    setup = commands.add_parser("setup-local", help="Choisir et qualifier un modèle local.")
    setup.add_argument("--profiles", type=Path, default=ROOT / "config.inference.example.json")
    setup.add_argument("--output", type=Path, default=ROOT / "reports" / "inference.local.json")
    setup.add_argument("--profile")
    setup.add_argument("--confirm", action="store_true")
    setup.add_argument("--pull", action="store_true")
    setup.add_argument("--trials", type=int, default=2)
    setup.add_argument("--minecraft-ram-gib", type=float, default=8)
    setup.add_argument("--minecraft-vram-gib", type=float, default=4)
    memory = commands.add_parser("memory", help="Consulter la mémoire locale sans lancer Minecraft.")
    memory.add_argument("--memory", type=Path, default=ROOT / "reports" / "worlds.sqlite3")
    memory.add_argument("--world", required=True)
    memory.add_argument("--backend", choices=("simulation", "forge"), required=True)
    memory.add_argument("--dimension", default="minecraft:overworld")
    memory.add_argument("--kind", choices=("observation", "place", "inventory"))
    memory.add_argument("--session-id")
    memory.add_argument("--max-age", type=float)
    memory.add_argument("--limit", type=int, default=100)
    memory.add_argument("--history", action="store_true")
    game = commands.add_parser("qualify-game", help="Qualifier les actions dans une instance Forge isolée.")
    game.add_argument("--telemetry", type=Path, required=True)
    game.add_argument("--session-id", required=True)
    game.add_argument("--hwnd", type=int, required=True)
    game.add_argument("--config", type=Path, required=True)
    for name in ("json", "mcp", "demo"):
        structured_parser = commands.add_parser(name)
        structured_parser.add_argument("--config", type=Path, default=ROOT / "config.example.json")
        mode = structured_parser.add_mutually_exclusive_group()
        mode.add_argument("--scenario", choices=("normal", "insufficient", "night", "stopped", "uncertain"),
                          default="normal")
        if name != "demo":
            mode.add_argument("--telemetry", type=Path)
            structured_parser.add_argument("--session-id")
            structured_parser.add_argument("--qualified-trial", type=Path)
            structured_parser.add_argument("--hwnd", type=int)
            structured_parser.add_argument("--agent-config", type=Path)
            structured_parser.add_argument("--profile")
            structured_parser.add_argument("--world")
            structured_parser.add_argument("--memory", type=Path)
        else:
            structured_parser.set_defaults(telemetry=None)
            structured_parser.add_argument("--mission", type=Path, default=ROOT / "missions/transfer.example.json")
    args = parser.parse_args()
    if args.command == "memory":
        return memory_query(args)
    if args.command == "setup-local":
        from runtime.local_setup import setup_local

        return setup_local(args.profiles, args.output, profile=args.profile, confirm=args.confirm,
                           pull=args.pull, trials=args.trials, minecraft_ram_gib=args.minecraft_ram_gib,
                           minecraft_vram_gib=args.minecraft_vram_gib, stop_requested=STOP_FILE.exists)
    if args.command == "qualify-game":
        from runtime.forge_control import qualify_game

        return qualify_game(config=Config.load(args.config), telemetry=args.telemetry,
                            session_id=args.session_id, hwnd=args.hwnd, reports=ROOT / "reports")
    if args.command == "screen-session":
        return screen_session_command(args)
    if args.command == "benchmark":
        if not 1 <= args.trials <= 20 or not 1 <= args.max_decisions <= 150:
            parser.error("--trials doit être entre 1 et 20 et --max-decisions entre 1 et 150")
        return benchmark(args)
    if args.command in {"json", "mcp", "demo"}:
        if args.command != "demo":
            if args.session_id and not args.telemetry:
                parser.error("--session-id exige --telemetry")
            if args.profile and not args.agent_config:
                parser.error("--profile exige --agent-config")
            if args.memory and args.world is None:
                parser.error("--memory exige --world")
            if args.qualified_trial and not (args.telemetry and args.session_id and args.hwnd and args.world):
                parser.error("--qualified-trial exige --telemetry, --session-id, --hwnd et --world")
            if args.hwnd and not args.qualified_trial:
                parser.error("--hwnd exige --qualified-trial")
            sys.stdin.reconfigure(encoding="utf-8")
        return structured(args)
    if args.command == "stop":
        STOP_FILE.touch()
        return {"stopped": True}
    screen = observe_screen_config(args) if args.command == "observe" else None
    desktop = Windows()
    if args.command == "status":
        from minecraftia.window_selection import classify, process_name

        criteria = load_window_criteria(args.config)
        games, unverifiable, rejected = classify(desktop.candidates(), criteria)
        # Seules les fenêtres d'un processus Java ou de la classe voulue sont détaillées (pas les autres applications).
        relevant = {name.lower() for name in criteria.processes}
        rejected = [item for item in rejected if process_name(item["executable"]) in relevant
                    or item["class_name"].lower() in {name.lower() for name in criteria.classes}]
        return {"games": games, "unverifiable": unverifiable, "rejected": rejected,
                "criteria": criteria.describe(), "stop_requested": STOP_FILE.exists()}
    lock = desktop.lock()
    try:
        if args.command == "reset-stop":
            STOP_FILE.unlink(missing_ok=True)
            return {"stopped": False}
        target = desktop.choose(args.hwnd, load_window_criteria(args.config))
        if args.command == "observe":
            return observe_screen(args, screen, desktop, target)
        if args.command == "capture":
            if args.capture.suffix.lower() != ".png":
                raise ValueError("La destination de capture doit porter l’extension .png.")
            if not (320 <= args.max_width <= 7680 and 0 <= args.wait <= 30):
                raise ValueError("Utiliser --max-width entre 320 et 7680, --wait entre 0 et 30.")
            if args.focus:
                desktop.focus(target)
            else:
                print(f"Placez Minecraft au premier plan dans les {args.wait:g} secondes.", file=sys.stderr)
                time.sleep(args.wait)
            return desktop.capture(target, args.capture, args.max_width)
        config = Config.load(args.config)
        desktop.check_stop()
        name = f"session-{uuid4().hex[:12]}"
        folder = ROOT / "captures" / name
        log_path = ROOT / "reports" / f"{name}.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"Journal {log_path}")
        print("Confirmez les réglages du README, dont l’attaque désaffectée et la zone inspectée.")
        if input("Saisir ARMER pour démarrer la session assistée > ").strip() != "ARMER":
            raise ValueError("Session annulée avant toute entrée.")
        with log_path.open("x", encoding="utf-8") as log:
            session(desktop, target, config, folder, log, run_action, STOP_FILE.touch, args.resume)
    finally:
        desktop.unlock(lock)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        result = main()
        if result is not None:
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
    except (ControlError, ValueError, OSError, EOFError, KeyboardInterrupt) as exc:
        print(json.dumps({"error": str(exc) or "Interruption"}, ensure_ascii=True), file=sys.stderr)
        sys.exit(1)
