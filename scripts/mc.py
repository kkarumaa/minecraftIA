"""MinecraftIA Windows entry point for observation and guarded actions."""

import argparse
import json
import multiprocessing
import os
import sys
import time
from contextlib import ExitStack, nullcontext
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from runtime.minecraft_control import STOP_FILE, ControlError, InputLockHeld, Windows, run_action

from minecraftia.serving import EOF, LineSource
from minecraftia.session import session
from minecraftia.state import Config
from minecraftia.window_selection import load_window_criteria


def structured(args):
    if getattr(args, "screen", False):  # backend écran (E6.6) : jamais sans --screen explicite
        return serve_screen(args)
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


def serve_backend(args, config, backend, streams=None, *, engine_factory=None, session_factory=None):
    """``engine_factory`` et ``session_factory`` (``(engine, memory, world, source, agent)``) remplacent ``Engine`` et
    ``ManagedSession`` : le backend écran y branche l'apprentissage par survol en mission (ID4, 10.54)."""
    from minecraftia.engine import VERSION, Engine

    engine = (engine_factory or Engine)(config, backend)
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
    inbound, outbound = streams if streams is not None else (sys.stdin, sys.stdout)
    if args.world is None:
        return serve(engine, inbound, outbound, agent)

    from minecraftia.manager import ManagedSession
    from minecraftia.memory import WorldMemory

    source = "screen" if getattr(args, "screen", False) else "forge" if args.telemetry else "simulation"
    managed = (session_factory or ManagedSession)(
        engine, WorldMemory(args.memory or ROOT / "reports" / "worlds.sqlite3"), args.world, source, agent)
    serve(engine, inbound, outbound, agent, managed)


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
    from minecraftia.state import load_pause_stops_time, load_require_day

    observer = build(hwnd, screen=screen, api=make_api(desktop), layout=make_layout(hwnd),
                     calibration_dir=ROOT / "reports" / "screen", require_day=load_require_day(args.config),
                     pause_stops_time=load_pause_stops_time(args.config))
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


def default_keyboard_layout(hwnd):
    from runtime.client_files import WindowsKeyboardLayout

    try:
        return WindowsKeyboardLayout(hwnd)
    except OSError:
        return None


def prepare_screen_control(args, *, desktop=None, build=None, make_layout=None, reports=None, trace_dir=None,
                           operator=False):
    """``ScreenControl`` **non démarré** (ni verrou d'entrées ni moniteur : ``with control`` les prend), partagé par
    ``screen-session`` et par ``json``/``mcp --screen``. Tout est vérifié avant la moindre fenêtre ou entrée : clé
    ``screen`` de la configuration, dossier de trace, fenêtre choisie sans ambiguïté (``--hwnd`` ou critères).
    Rend ``(control, config, hwnd, reports)``. ``operator`` : session d'opérateur, qui exécute aussi ``sleep`` (E8.4).
    Les dépendances de plateforme se remplacent pour les tests."""
    from runtime.screen_control import INTERNAL_QUALIFIED, OPERATOR_QUALIFIED, SESSION_QUALIFIED, build_screen_control

    from minecraftia.state import load_breaking, load_pause_stops_time, load_screen_config

    screen = load_screen_config(args.config)
    if screen is None or screen.instance_dir is None:
        raise ValueError("La configuration (--config) doit porter la clé « screen » avec au moins instance_dir "
                         "(voir le README).")
    config = Config.load(args.config)
    breaking = load_breaking(args.config, config)  # clé facultative ``breaking`` : absente, rien ne casse
    desktop = Windows() if desktop is None else desktop
    build = build_screen_control if build is None else build
    make_layout = default_keyboard_layout if make_layout is None else make_layout
    reports = ROOT / "reports" if reports is None else Path(reports)
    if trace_dir is not None:  # validé avant toute construction ; liens et jonctions résolus
        trace_dir = Path(os.path.normpath(Path(trace_dir).absolute())).resolve()
        allowed = [Path(os.path.normpath(Path(folder).absolute())).resolve() for folder in (reports, ROOT / "captures")]
        if not any(trace_dir != folder and trace_dir.is_relative_to(folder) for folder in allowed):
            raise ValueError("--trace-dir doit désigner un sous-dossier de reports/ ou de captures/.")
    target = desktop.choose(args.hwnd, load_window_criteria(args.config))
    hwnd = target["hwnd"]
    control = build(hwnd, desktop=desktop, target=target, screen=screen, layout=make_layout(hwnd),
                    calibration_dir=reports / "screen", aim_path=reports / "screen" / "aim.json",
                    qualified=OPERATOR_QUALIFIED if operator else SESSION_QUALIFIED, start=False,
                    require_day=config.require_day, pause_stops_time=load_pause_stops_time(args.config),
                    **({"breaking": breaking} if breaking is not None else {}))
    if trace_dir is not None:
        control.trace_dir = trace_dir
    # Poser un bloc (docs/monde-poser.md) : permission ``placing`` de la session ; absente, ``place_block`` n'est pas
    # offert. Les stations déclarées ne sont jamais posables.
    from minecraftia.block_place import load_placing

    stations = (*config.chests, *([config.bed] if config.bed is not None else []), *config.crafting_tables,
                *config.furnaces)
    placing = load_placing(args.config, config.zone, stations)
    if placing is not None:  # absente : ``ScreenControl.placing`` reste ``None`` (capacité non offerte)
        control.placing = placing
    # Survie (docs/monde-survie.md S5, S8) : permission ``fighting`` (absente : ``attack_entity`` non offert) et seuils
    # ``survival`` des sous-missions (défauts si la clé manque), repris par ``Engine`` à sa création.
    from minecraftia.state import load_fighting, load_survival, load_water

    fighting = load_fighting(args.config)
    if fighting is not None:
        control.fighting = fighting
    survival = load_survival(args.config)  # validée même quand le contrôleur de test ne la garde pas
    # E8.5 lot 1 : capacités internes de sous-mission (craft, smelt, collect) et livre de recettes de la session, lu
    # à la première utilisation (même source que la commande ``craft`` de ``screen-session``). Jamais au catalogue de la
    # manageuse : ``Engine.propose`` ne les accepte qu'avec ``internal=True``, que le protocole ne passe pas.
    if hasattr(control, "internal"):  # un contrôleur de test minimal n'a pas ces attributs
        control.internal = frozenset(INTERNAL_QUALIFIED)
        control.recipe_book = lambda: session_recipe_book(args.config, control)
        control.survival_limits = survival
        control.water_settings = load_water(args.config)  # clé facultative ``water`` : durée maximale d'une plongée
    return control, config, hwnd, reports


def session_recipe_book(config_path, control):
    """``RecipeBook`` de la commande ``craft`` de ``screen-session`` (E8.2) : lu à la première utilisation seulement,
    en lecture seule, depuis le jar du client de ``screen.instance_dir`` et les jars de mods (``recipe_files.cached``),
    puis gardé pour la session."""
    from runtime.recipe_files import cached

    from minecraftia.state import load_screen_config

    screen = load_screen_config(config_path)
    version = control._client_version()
    return cached(screen.instance_dir, version).book


def screen_session_command(args, *, desktop=None, build=None, session=None, make_layout=None, reports=None):
    """Session interactive d'opérateur par écran (E6.4) : lecture et entrées Windows seulement, armée par saisie
    explicite. Les dépendances de plateforme se remplacent pour les tests."""
    from runtime.screen_control import screen_session

    session = screen_session if session is None else session
    control, config, hwnd, reports = prepare_screen_control(
        args, desktop=desktop, build=build, make_layout=make_layout, reports=reports,
        trace_dir=getattr(args, "trace_dir", None), operator=True)
    with control:  # verrou d'entrées unique de la session et moniteur de relâchement
        return session(control, config, reports=reports, hwnd=hwnd, focus=args.focus,
                       recipes=lambda: session_recipe_book(args.config, control))


class ServeJournal:
    """Journal JSON Lines de ``json``/``mcp --screen`` dans ``reports/`` (dossier ignoré) et filtre du flux : écrit
    chaque requête et chaque réponse ainsi que les entrées de journal de ``ScreenControl`` apparues entre-temps, et met
    fin au service si l'arrêt d'urgence (F8 ou fichier d'arrêt) est levé avant une requête. ``destination`` reçoit les
    réponses telles quelles (le flux de protocole reste seul sur la sortie standard)."""

    def __init__(self, log, control, destination):
        self.log, self.control, self.destination = log, control, destination
        self.buffer, self.sent, self.status, self.reason = "", 0, "closed", "input_closed"
        self.managed = None  # ``ManagedSession`` du service (posée à sa création) : sous-mission en cours à l'arrêt

    def event(self, **fields):
        self.log.write(json.dumps({**fields, "at": time.time()}, ensure_ascii=True, allow_nan=False, default=str)
                       + "\n")
        self.log.flush()

    def requests(self, source):
        """Flux des requêtes servies : l'arrêt d'urgence est vérifié et chaque requête journalisée **dans le fil
        appelant** (le fil principal, E8.5 lot 2) ; ``source`` peut être un ``LineSource`` (lecture avec délai)."""
        return JournalRequests(self, source)

    def write(self, text):
        self.destination.write(text)
        self.buffer += text
        *lines, self.buffer = self.buffer.split("\n")
        for line in lines:
            self.event(event="response", line=line)
            entries = [entry for entry in self.control.journal_dicts() if entry["index"] > self.sent]
            self.sent = max([self.sent, *(entry["index"] for entry in entries)])
            if entries:
                self.event(event="control", entries=entries)

    def attach(self, managed):
        """Session gérée du service : l'arrêt d'urgence ne ferme pas le service tant qu'un compte rendu de sous-mission
        reste à rendre."""
        self.managed = managed
        return managed

    def flush(self):
        self.destination.flush()

    def close(self):
        self.event(event="closed", status=self.status, reason=self.reason)


class JournalRequests:
    """Requêtes de ``ServeJournal`` : itérable (``for line in …``, bloquant, comme l'ancien générateur) et lisible avec
    délai (``get``, utilisé par ``serving.request_lines`` pour alterner requêtes et pas de sous-mission)."""

    def __init__(self, journal, source):
        self.journal = journal
        self.source = source if hasattr(source, "get") else LineSource(source)
        self.finished = False

    def get(self, timeout=None):
        if self.finished:
            return EOF
        line = self.source.get(timeout)
        if line is None or line is EOF:
            return line
        journal = self.journal
        managed = journal.managed
        try:
            journal.control.inputs.desktop.check_stop()
        except ControlError as error:
            journal.status, journal.reason = "stopped", str(error)
            if managed is not None and managed.keeps_serving_after_stop():
                # Sous-mission en cours ou conclue ``stopped`` : le compte rendu reste à rendre (``request_status``,
                # ``request_cancel``). Le service reste ouvert ; la session refuse toute autre opération tant que
                # l'arrêt est levé et rien n'est envoyé (le pas de but vérifie l'arrêt avant toute entrée).
                managed.emergency_stop = True
                journal.event(event="stop", reason=str(error))
            else:  # rien n'est envoyé après l'arrêt d'urgence ; la requête n'est pas servie
                self.finished = True
                return EOF
        else:
            if managed is not None:
                managed.emergency_stop = False
        journal.event(event="request", line=line.rstrip("\r\n"))
        return line

    def __iter__(self):
        return self

    def __next__(self):
        line = self.get(None)
        if line is EOF:
            raise StopIteration
        return line


def with_collect_settings(session, config_path):
    """Réglages facultatifs de ``collect_drops`` (clé ``collect_drops`` de la configuration, docs/monde-ramasser.md)
    portés par la session ; absents : valeurs par défaut."""
    from minecraftia.collect_drops import load_collect_drops

    session.collect_settings = load_collect_drops(config_path)
    return session


def serve_screen(args, *, desktop=None, build=None, make_layout=None, reports=None, source=None, destination=None):
    """``json``/``mcp --screen`` (E6.6) : le même ``Engine.propose`` que les autres origines, sur ``ScreenControl``.

    Pas de saisie d'armement possible (l'entrée standard est le canal du protocole) : l'armement tient à ``--screen``
    explicite, à la clé ``screen`` de la configuration et à une fenêtre choisie sans ambiguïté, avant toute lecture ou
    entrée. F8 ou le fichier d'arrêt mettent fin au service avant la requête suivante, verrou d'entrées unique et
    ``close()`` à la sortie (relâchement), journal dans ``reports/``. ``--world`` est obligatoire : la mémoire des
    missions est celle des autres backends, avec le monde préfixé ``screen.`` (``ManagedSession``)."""
    from runtime.screen_control import SESSION_QUALIFICATION, LearningEngine, screen_managed_session

    if args.world is None:
        raise ValueError("--screen exige --world (mémoire des missions préfixée « screen. »).")
    control, config, hwnd, reports = prepare_screen_control(
        args, desktop=desktop, build=build, make_layout=make_layout, reports=reports)
    control.auto_park = True  # aucun opérateur n'appelle l'entretien : le stationnement avant lecture est interne
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"screen-{args.command}-{uuid4().hex}.jsonl"
    source = sys.stdin if source is None else source
    destination = sys.stdout if destination is None else destination
    with ExitStack() as stack:
        try:
            stack.enter_context(control)  # prend le verrou d'entrées unique et démarre le moniteur
        except InputLockHeld as error:
            refuse_input_lock(args, error, destination)
            raise SystemExit(1) from error
        log = stack.enter_context(path.open("x", encoding="utf-8"))
        journal = ServeJournal(log, control, destination)
        journal.event(event="start", version=1, command=args.command, hwnd=hwnd, qualified=sorted(control.qualified),
                      qualification=SESSION_QUALIFICATION)
        print(f"Backend écran : des entrées Windows réelles seront envoyées. Journal {path}. "
              "Arrêt d'urgence : F8 ou fichier d'arrêt.", file=sys.stderr)
        try:
            serve_backend(args, config, control, streams=(journal.requests(source), journal),
                          engine_factory=LearningEngine,  # identification par survol en mission (ID4, 10.54)
                          session_factory=lambda *parts: journal.attach(with_collect_settings(
                              screen_managed_session(*parts, control), args.config)))
        except BaseException as error:
            journal.status, journal.reason = "error", type(error).__name__
            raise
        finally:
            journal.close()


def refuse_input_lock(args, error, destination):
    """Un autre processus garde le verrou d'entrées : message lisible en français sur stderr et erreur de protocole
    au code stable ``input_lock_held`` sur la sortie du serveur (une ligne, sans attendre de requête). Aucune entrée
    ni journal ; l'appelant sort avec un code non nul. Ajout additif v1, 2026-12-15."""
    from minecraftia.engine import VERSION

    code, message = error.code, str(error)
    print(message, file=sys.stderr, flush=True)
    if args.command == "mcp":  # JSON-RPC : erreur sans requête en cours (id nul), motif stable dans ``data``
        reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": message, "data": {"code": code}}}
    else:
        reply = {"version": VERSION, "error": {"code": code, "message": message}}
    print(json.dumps(reply, ensure_ascii=True, allow_nan=False), file=destination, flush=True)


def memory_query(args):
    from minecraftia.memory import WorldMemory

    if not args.memory.is_file():
        raise ValueError("Le fichier de mémoire n’existe pas.")
    world = WorldMemory(args.memory)
    world_id = f"{args.backend}.{args.world}"
    if args.clear_terrain:
        return {"terrain_cleared": world.clear_terrain(world_id, args.dimension)}
    if args.terrain:
        return {"terrain": world.terrain_summary(world_id, args.dimension)}
    if getattr(args, "clear_blocks", False):
        return {"blocks_cleared": world.clear_block_map(world_id, args.dimension)}
    if getattr(args, "blocks", False):
        return {"blocks": world.block_map_summary(world_id, args.dimension)}
    return {"facts": world.query(
        world_id, args.dimension, kind=args.kind, session_id=args.session_id,
        max_age=args.max_age, limit=args.limit, history=args.history,
    )}


ABANDON_WORD = "ABANDONNER"


def abandon_command(args, *, read_line=input, reports=None, clock=time.time, write=None):
    """Abandon explicite d'une attente, **réservé au joueur** : commande d'opérateur, absente de ``json`` et de ``mcp``.

    Affiche la requête (identifiant, action, statut, âge, mission), exige la saisie de ``ABANDONNER`` puis note
    l'effet **inconnu** (statut ``abandoned``) : la mission concernée reste suspendue, le monde de mémoire est libéré,
    aucune entrée n'est envoyée et aucune fenêtre n'est ouverte. Toute autre saisie ne change rien. Un abandon déjà
    enregistré est rendu tel quel sans saisie ; une requête terminée est refusée. Chaque tentative est journalisée
    sous ``reports/abandon-<id>.jsonl`` (dossier ignoré)."""
    from minecraftia.manager import abandon_request
    from minecraftia.memory import WorldMemory

    if not args.memory.is_file():
        raise ValueError("Le fichier de mémoire n’existe pas.")
    write = (lambda text: print(text, file=sys.stderr)) if write is None else write
    dimension = args.dimension or Config.load(args.config or ROOT / "config.example.json").dimension
    world = f"{args.backend}.{args.world}"
    memory = WorldMemory(args.memory)
    record = memory.get(world, dimension, args.request_id)
    if record is None:
        raise ValueError("Requête inconnue dans ce monde et cette dimension : rien n’a changé.")
    if record["status"] == "abandoned":
        return {"abandoned": True, "changed": False, "request": record}
    if record["status"] not in ("pending", "uncertain"):
        raise ValueError(f"La requête est terminée ({record['status']}) : seule une attente peut être abandonnée.")
    action = (record["prepared"] or {}).get("action") or (record["result"] or {}).get("action") or record["request"]
    action = action.get("action", action) if isinstance(action, dict) else action
    mission = record["request"].get("mission_id")
    age = max(0.0, clock() - record["started_at"])
    summary = {"world": world, "dimension": dimension, "request_id": record["request_id"],
               "status": record["status"], "mission_id": mission, "age_seconds": round(age, 1),
               "action": action.get("name") if isinstance(action, dict) else None}
    reports = ROOT / "reports" if reports is None else Path(reports)
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"abandon-{uuid4().hex}.jsonl"
    with path.open("x", encoding="utf-8") as log:
        def event(**fields):
            log.write(json.dumps({**fields, "at": clock()}, ensure_ascii=True, allow_nan=False, default=str) + "\n")
            log.flush()

        event(event="shown", **summary)
        write(f"Journal {path}")
        write("Requête en attente : " + json.dumps(summary, ensure_ascii=False))
        write("L’abandon note l’effet INCONNU (ni confirmé ni absent), suspend la mission concernée et libère le "
              "monde de mémoire. Aucune entrée n’est envoyée ni renvoyée ; vérifiez l’état du jeu avant de continuer.")
        answer = read_line(f"Saisir {ABANDON_WORD} pour abandonner cette attente > ").strip()
        if answer != ABANDON_WORD:
            event(event="cancelled")
            raise ValueError("Abandon annulé : rien n’a changé.")
        done = abandon_request(memory, world, dimension, args.request_id)
        event(event="abandoned", request_id=args.request_id, status=done["status"])
    return {"abandoned": True, "changed": True, "journal": str(path), "request": done}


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
    choices = commands.add_parser("qualify-choices", help="Mesurer les choix de buts du modèle local qualifié.")
    choices.add_argument("--profiles", type=Path, default=ROOT / "reports" / "inference.local.json")
    choices.add_argument("--output", type=Path)
    choices.add_argument("--profile")
    choices.add_argument("--trials", type=int, default=2)
    choices.add_argument("--choice-timeout", type=float, help="Délai par choix, en secondes (0 à 600).")
    memory = commands.add_parser("memory", help="Consulter la mémoire locale sans lancer Minecraft.")
    memory.add_argument("--memory", type=Path, default=ROOT / "reports" / "worlds.sqlite3")
    memory.add_argument("--world", required=True)
    memory.add_argument("--backend", choices=("simulation", "forge", "screen"), required=True)
    memory.add_argument("--dimension", default="minecraft:overworld")
    memory.add_argument("--kind", choices=("observation", "place", "inventory"))
    memory.add_argument("--session-id")
    memory.add_argument("--max-age", type=float)
    memory.add_argument("--limit", type=int, default=100)
    memory.add_argument("--history", action="store_true")
    terrain = memory.add_mutually_exclusive_group()
    terrain.add_argument("--terrain", action="store_true", help="Résumé de la carte du terrain enregistrée.")
    terrain.add_argument("--clear-terrain", action="store_true", help="Effacer la carte du terrain de ce monde.")
    terrain.add_argument("--blocks", action="store_true", help="Résumé de la carte des blocs prouvés enregistrée.")
    terrain.add_argument("--clear-blocks", action="store_true",
                         help="Effacer la carte des blocs prouvés de ce monde et de cette dimension.")
    abandon = commands.add_parser(
        "abandon", help="Abandonner une attente laissée par un processus terminé (opérateur ; effet noté inconnu).")
    abandon.add_argument("--memory", type=Path, default=ROOT / "reports" / "worlds.sqlite3")
    abandon.add_argument("--world", required=True)
    abandon.add_argument("--backend", choices=("simulation", "forge", "screen"), default="screen")
    abandon.add_argument("--request-id", required=True)
    abandon.add_argument("--dimension")
    abandon.add_argument("--config", type=Path, help="Configuration dont la dimension sert de portée.")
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
            mode.add_argument("--screen", action="store_true",
                              help="Piloter le moteur par le backend écran (clé « screen » de --config, entrées "
                                   "Windows réelles ; exige --world ; --hwnd facultatif).")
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
    if args.command == "abandon":
        return abandon_command(args)
    if args.command == "setup-local":
        from runtime.local_setup import setup_local

        return setup_local(args.profiles, args.output, profile=args.profile, confirm=args.confirm,
                           pull=args.pull, trials=args.trials, minecraft_ram_gib=args.minecraft_ram_gib,
                           minecraft_vram_gib=args.minecraft_vram_gib, stop_requested=STOP_FILE.exists)
    if args.command == "qualify-choices":
        from minecraftia.choices import qualify_choices_profile

        return qualify_choices_profile(args.profiles, args.output or args.profiles, profile=args.profile,
                                       trials=args.trials, timeout_seconds=args.choice_timeout,
                                       stop_requested=STOP_FILE.exists)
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
            if args.screen and args.world is None:
                parser.error("--screen exige --world (mémoire des missions préfixée « screen. »)")
            if args.screen and args.qualified_trial:
                parser.error("--screen est incompatible avec --qualified-trial")
            if args.hwnd and not (args.qualified_trial or args.screen):
                parser.error("--hwnd exige --qualified-trial ou --screen")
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
