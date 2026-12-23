"""Sous-missions asynchrones de la manageuse (E8.5 lot 2, protocole v1 par ajouts seulement).

``delegate`` avec ``criteria: {"goal": {...}}`` confie un but (``goals.parse_goal``) à l'agent local et **répond tout de
suite** (``in_progress``, délai annoncé). Le but progresse ensuite par pas bornés (``GoalRun.step``), **dans le fil
principal du serveur**, entre deux requêtes de la manageuse (``serving.request_lines``) : aucun accès concurrent au
moteur, au lecteur d'écran ni à la mémoire.

Règles pendant une sous-mission :

- la manageuse n'obtient **aucune observation** tant que le délai annoncé n'est pas dépassé et que l'agent n'a pas rendu
  la main plus tôt (``state``, ``context``, ``mission_verify`` refusés ``sub_mission_active`` avec le délai restant) ;
- aucune action de la manageuse (``execute``, ``mission_execute``, ``mission_advance``, nouveau ``delegate``,
  ``request_reconcile``) n'est servie tant que la sous-mission n'est pas terminée ou annulée, **même après
  l'échéance** :
  elle continue (jusqu'à son budget propre) plutôt que d'être abandonnée au milieu d'un menu ou d'une cuisson ;
- restent permis, sans observation ni entrée : suivi (``request_status``), annulation (``request_cancel``),
  ``mission_status``, ``memory``, ``capabilities``, ``recipe``, et la préparation d'une mission (``mission_create``,
  ``mission_plan``, ``mission_define``).

Mémoire : une ligne de la table ``requests`` existante, ``in_progress`` puis ``succeeded``, ``blocked``, ``cancelled``,
``unverified`` (but non prouvé : le ``result.status`` vaut ``uncertain`` ; la colonne évite l'index des requêtes non
résolues, que garde l'étape ``<request_id>#<n>`` incertaine) ou ``interrupted`` (redémarrage du serveur : aucune entrée
rejouée). Chaque pas est une requête durable ``<request_id>#<n>`` (même circuit que les autres actions, effet incertain
réconciliable par ``request_reconcile``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .bucket_run import BucketGoal, BucketRun, announce_bucket
from .collect_drops import CollectDropsGoal, CollectSettings
from .collect_run import CollectRun, announce_collect
from .crafting_plan import PlanTooLarge, bill_of_materials
from .engine import ITEM, Stopped
from .explore import FindGoal, announce_find
from .fish_run import FishGoal, FishRun, announce_fish
from .goals import (
    ASYNC_POLL,
    CHOICE_ALLOWANCE,
    DEFAULT_MAX_ACTIONS,
    FindRun,
    GoalRun,
    SmeltGoal,
    agent_choice_decider,
    announce_goal,
    goal_budget,
    parse_goal,
)
from .harvest import HarvestGoal
from .harvest_run import announce_harvest, runner
from .memory import SUB_MISSION_FINAL, SUB_MISSION_STATES
from .move_run import MoveGoal, MoveRun, announce_move
from .place_plan import PlaceBlocksGoal, PlacePlanRun, announce_place, placed_from_record
from .smelting import job_snapshot
from .state import GoalRefused, SubMissionActive, Uncertain

# Opérations permises pendant une sous-mission (sans observation ni entrée) ; ``delegate`` décide lui-même (rejeu).
ALWAYS = frozenset({"capabilities", "memory", "mission_status", "request_status", "request_cancel", "recipe",
                    "mission_create", "mission_plan", "mission_define", "delegate"})
# Opérations encore servies pendant un arrêt d'urgence : ni observation ni entrée.
FOLLOW_UP = frozenset({"capabilities", "memory", "mission_status", "request_status", "request_cancel", "recipe"})
# Lectures de l'écran : refusées jusqu'à l'échéance ou au retour anticipé de l'agent.
OBSERVE = frozenset({"state", "context", "mission_verify"})
SAVE_EVERY = 5.0  # s au plus entre deux enregistrements de la progression quand rien d'autre n'a changé
MAX_ID = 118  # identifiant de sous-mission : ``#<n>`` s'y ajoute pour chaque pas (128 caractères au plus)
FINAL_OF = {"succeeded": "succeeded", "blocked": "blocked", "cancelled": "cancelled", "uncertain": "unverified",
            "interrupted": "interrupted"}
CANCEL_REASONS = ("cancelled", "service_closed")


@dataclass
class ActiveSubMission:
    request_id: str
    mission_id: str
    goal: dict
    run: GoalRun
    env: object
    announce: dict
    started: float  # horloge de l'environnement
    started_unix: float
    step_no: int = 0
    step_ids: list = field(default_factory=list)
    saved_key: tuple | None = None
    saved_at: float = 0.0

    @property
    def deadline(self):
        return self.started + self.announce["deadline_seconds"]


class SubMissionMixin:
    """Méthodes de ``ManagedSession`` pour les sous-missions asynchrones. ``goal_env_factory`` : ``performer ->
    GoalEnv``
    (le backend écran le branche) ; ``recipe_book`` : appelable sans argument qui rend le ``RecipeBook`` de la session.
    Sans eux, les buts et ``recipe`` sont refusés proprement (simulation, Forge)."""

    goal_env_factory = None
    recipe_book = None
    # Réglages de ``collect_drops`` (``collect_drops.load_collect_drops``) ; ``None`` : valeurs par défaut.
    collect_settings = None
    # Remplace le décideur de choix tiré de l'agent local de la session (tests) : appelable sans argument.
    choice_decider_factory = None

    emergency_stop = False  # posé par le transport tant que F8 ou le fichier d'arrêt est levé
    stopped_sub_mission = False  # une sous-mission de ce service a été conclue ``stopped``

    def init_sub_missions(self):
        self.active = None
        self.interrupted = self.memory.interrupt_in_progress(
            *self.scope, reason="Serveur redémarré : sous-mission interrompue, aucune entrée rejouée.")

    # -- gardes ---------------------------------------------------------------------------------------------

    def busy(self):
        return self.active is not None

    def remaining(self, active=None):
        active = active or self.active
        return max(0.0, active.deadline - active.env.now())

    def refusal(self, operation):
        """``SubMissionActive`` pour ``operation`` : délai restant, phase et prochaine consultation conseillée."""
        active = self.active
        remaining = self.remaining(active)
        overdue = remaining <= 0
        details = {"request_id": active.request_id, "phase": active.run.phase,
                   "remaining_seconds": round(remaining, 1), "overdue": overdue,
                   "next_poll_seconds": active.announce["next_poll_seconds"]}
        if overdue:
            why = ("l'échéance annoncée est passée sans retour de l'agent : les lectures (state, context, "
                   "mission_verify) sont permises, mais aucune action de la manageuse tant que la sous-mission n'est "
                   "pas terminée ; request_cancel l'arrête")
        else:
            why = f"aucune observation ni action avant l'échéance (reste {remaining:.0f} s) ou le retour de l'agent"
        return SubMissionActive(f"Une sous-mission est en cours ({active.request_id}) : {why}. Suivre par "
                                "request_status, annuler par request_cancel.", details)

    def guard_operation(self, operation):
        """Refuse sans effet l'opération qui observerait ou agirait pendant la sous-mission (``SubMissionActive``)."""
        if self.emergency_stop and operation not in FOLLOW_UP:
            raise Stopped("Arrêt d'urgence (F8 ou fichier d'arrêt) : seuls le suivi et l'annulation de la "
                          "sous-mission, la mémoire et les lectures sans observation sont servis tant qu'il est levé.")
        if self.active is None or operation in ALWAYS:
            return
        if operation in OBSERVE and self.remaining() <= 0:
            return
        raise self.refusal(operation)

    def active_summary(self):
        active = self.active
        if active is None:
            return None
        remaining = self.remaining(active)
        return {"request_id": active.request_id, "mission_id": active.mission_id, "phase": active.run.phase,
                "remaining_seconds": round(remaining, 1), "overdue": remaining <= 0}

    # -- démarrage --------------------------------------------------------------------------------------------

    def resume_snapshot(self, resume_id):
        row = self.memory.get(*self.scope, resume_id)
        if row is None or row["status"] not in SUB_MISSION_FINAL:
            raise GoalRefused("resume : aucune sous-mission terminée, annulée ou interrompue sous cet identifiant.")
        job = (row["result"] or {}).get("job")
        if not isinstance(job, dict):
            raise GoalRefused("resume : cette sous-mission n'a laissé aucune cuisson mémorisée à reprendre.")
        return job

    def make_choice_decider(self):
        """Décideur de choix d'un but : celui de l'agent local de la session (``goals.agent_choice_decider``), ou
        ``None`` sans agent (les choix restent alors ``choice_unqualified``). Rien n'est lu ni appelé ici : le profil
        du modèle n'est lu qu'au premier moment de choix, pour que ``delegate`` réponde tout de suite."""
        if self.choice_decider_factory is not None:
            return self.choice_decider_factory()
        return agent_choice_decider(getattr(self, "agent", None))

    def delegate_goal(self, mission_id, request_id, objective, goal):
        """``delegate`` d'un but : validation, délai annoncé, ligne ``in_progress``, réponse immédiate. Aucune lecture
        du jeu, aucune entrée. Invalide, sans livre de recettes ou sous-mission déjà en cours : refus sans entrée
        ni ligne."""
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= MAX_ID:
            raise Uncertain(f"Identifiant de sous-mission : 1 à {MAX_ID} caractères.")
        request = {"op": "delegate", "mission_id": mission_id, "objective": objective, "criteria": {"goal": goal}}
        previous = self.replay(request_id, request)
        if previous is not None:  # rejeu d'une réponse perdue : le suivi courant, rien n'est relancé
            return self.request_status(request_id)
        # préférence lue au moment du ``delegate`` ; sans mission (ramassage enchaîné à un ``execute`` direct,
        # décision du joueur du 2026-12-18 : casser puis ramasser relève de l'agent local), aucune préférence
        night = None if mission_id is None else self.mission(mission_id)["mission"].get("night")
        if self.active is not None:
            raise self.refusal("delegate")
        if self.goal_env_factory is None:
            raise GoalRefused("Ce backend n'exécute pas de buts de sous-mission (backend écran seulement).",
                              "goal_unavailable")
        try:
            parsed = parse_goal(goal, self.engine.config)
        except Uncertain as error:
            raise GoalRefused(str(error)) from error
        if self.memory.pending(*self.scope) is not None:
            raise Uncertain("La requête en attente doit être réconciliée.")
        if isinstance(parsed, CollectDropsGoal):  # ni livre de recettes, ni choix, ni lecture de l'heure
            settings = self.collect_settings or CollectSettings()
            env = self.goal_env_factory(self.goal_performer)
            announce = announce_collect(parsed, settings)
            run = CollectRun(parsed, env, settings=settings, max_actions=DEFAULT_MAX_ACTIONS,
                             max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        if isinstance(parsed, PlaceBlocksGoal):  # plan de poses : ni livre de recettes, ni choix
            return self.delegate_place_plan(mission_id, request_id, request, goal, parsed)
        if isinstance(parsed, HarvestGoal):  # récolte (docs/monde-recolter.md) : ni livre, ni choix, ni heure
            settings = self.collect_settings or CollectSettings()
            env = self.goal_env_factory(self.goal_performer)
            if getattr(env, "breaking", None) is None:
                raise GoalRefused("harvest : la session n'autorise aucun cassage (clé breaking absente).",
                                  "breaking_not_permitted")
            announce = announce_harvest(parsed, settings)
            run = runner(parsed)(parsed, env, settings=settings,
                             max_actions=max(DEFAULT_MAX_ACTIONS, announce["actions_bound"]),
                             max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        if isinstance(parsed, FindGoal):  # recherche d'une ressource (lot B du déplacement) : ni recettes ni choix
            env = self.goal_env_factory(self.goal_performer)
            announce = announce_find(parsed)
            run = FindRun(parsed, env, max_actions=DEFAULT_MAX_ACTIONS,
                          max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        if isinstance(parsed, FishGoal):  # pêche (docs/eau-et-bateaux.md, C3) : ni recettes, ni choix, ni heure
            env = self.goal_env_factory(self.goal_performer)
            announce = announce_fish(parsed)
            run = FishRun(parsed, env, max_actions=announce["actions_bound"],
                          max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        if isinstance(parsed, MoveGoal):  # trajet (docs/eau-et-bateaux.md, A4) : ni recettes, ni choix, ni heure
            env = self.goal_env_factory(self.goal_performer)
            announce = announce_move(parsed)
            run = MoveRun(parsed, env, max_actions=announce["actions_bound"],
                          max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        if isinstance(parsed, BucketGoal):  # seau (docs/eau-et-bateaux.md, C1) : ni recettes, ni choix, ni heure
            env = self.goal_env_factory(self.goal_performer)
            announce = announce_bucket(parsed)
            run = BucketRun(parsed, env, max_actions=announce["actions_bound"],
                            max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
            return self.start_goal(mission_id, request_id, request, goal, run, env, announce)
        snapshot = remaining_cook = None
        if isinstance(parsed, SmeltGoal) and parsed.resume is not None:
            snapshot = self.resume_snapshot(parsed.resume)
            wall = self.memory.wall_clock()
            remaining_cook = max(0.0, float(snapshot.get("started_unix", wall)) + float(snapshot.get("duration", 0))
                                 - wall)
        env = self.goal_env_factory(self.goal_performer)
        book = None
        if snapshot is None:
            try:
                book = env.book
            except Uncertain as error:
                raise GoalRefused(str(error), getattr(error, "code", "no_recipe_book")) from error
        chooser = self.make_choice_decider()
        announce = announce_goal(parsed, book, remaining_cook=remaining_cook,
                                 choice_seconds=CHOICE_ALLOWANCE if chooser is not None else 0.0)
        run = GoalRun(parsed, env, max_actions=DEFAULT_MAX_ACTIONS, max_seconds=goal_budget(
            announce["deadline_seconds"]), poll=ASYNC_POLL, resume=snapshot, chooser=chooser,
            objective=objective if isinstance(objective, str) else "", night=night)
        return self.start_goal(mission_id, request_id, request, goal, run, env, announce)

    def place_resume(self, resume_id):
        """Poses déjà prouvées d'une sous-mission ``place_blocks`` terminée, annulée ou interrompue (``resume``) :
        liste de ``(cible, objet)`` sautés par la reprise. ``GoalRefused`` sinon. Aucune lecture du jeu."""
        row = self.memory.get(*self.scope, resume_id)
        if row is None or row["status"] not in SUB_MISSION_FINAL:
            raise GoalRefused("resume : aucune sous-mission terminée, annulée ou interrompue sous cet identifiant.")
        try:
            return placed_from_record(row)
        except Uncertain as error:
            raise GoalRefused(str(error)) from error

    def delegate_place_plan(self, mission_id, request_id, request, goal, parsed):
        """``delegate`` d'un but ``place_blocks`` (docs/monde-poser.md, « Plan de poses ») : chaque pas passe par
        ``goal_performer`` (requête durable ``<sous-mission>#<n>``) ; le dernier résultat complet du moteur (champs
        additifs ``place`` et ``hotbar``) est rendu au but par ``details`` ; l'objet tenu est lu par le backend
        (``held_item``) s'il sait le faire. Aucune lecture du jeu, aucune entrée ici."""
        done = self.place_resume(parsed.resume) if parsed.resume is not None else ()
        last = {}

        def performer(name, args, observation):
            result = self.goal_performer(name, args, observation)
            last["value"] = result
            return result

        env = self.goal_env_factory(performer)
        announce = announce_place(parsed, done)
        run = PlacePlanRun(parsed, env, held=getattr(getattr(self.engine, "backend", None), "held_item", None),
                           details=lambda: last.pop("value", None), done=done,
                           max_actions=announce["actions_bound"],
                           max_seconds=goal_budget(announce["deadline_seconds"]), poll=ASYNC_POLL)
        return self.start_goal(mission_id, request_id, request, goal, run, env, announce)

    def start_goal(self, mission_id, request_id, request, goal, run, env, announce):
        """Enregistre la ligne ``in_progress`` d'un but validé et rend la réponse immédiate de ``delegate``."""
        latest = self.engine.latest
        active = ActiveSubMission(request_id, mission_id, goal, run, env, announce, env.now(),
                                  self.memory.wall_clock())
        self.memory.begin_sub_mission(*self.scope, request_id, request,
                                      session_id=latest.session_id if latest is not None else "unobserved",
                                      progress=json.loads(json.dumps(self.progress_record(active), default=str)))
        self.active = active
        if hasattr(env, "reconciler"):
            env.reconciler = self.reconcile_goal_step
        return {"request_id": request_id, "mission_id": mission_id, "status": "in_progress", "kind": "goal",
                "phase": run.phase, **announce, "remaining_seconds": announce["deadline_seconds"],
                "observations": "refused_until_deadline_or_return"}

    # -- progression --------------------------------------------------------------------------------------------

    def progress_record(self, active, status="in_progress"):
        run, env = active.run, active.env
        record = {"status": status, "action": None, "kind": "goal", "goal": active.goal,
                  "announced": active.announce, "started_unix": active.started_unix, **run.progress(),
                  "step_requests": list(active.step_ids)}
        job = getattr(env, "smelt_job", lambda: None)()
        if job is not None:
            record["job"] = job_snapshot(job, env.now(), self.memory.wall_clock())
        return record

    def save_progress(self, active, *, force=False):
        run = active.run
        # attente : pas d'écriture par tour
        phase = "cooking" if run.phase in ("smelt_wait", "smelt_read") else run.phase
        key = (phase, run.actions, len(active.step_ids))
        now = active.env.now()
        if not force and key == active.saved_key and now - active.saved_at < SAVE_EVERY:
            return
        active.saved_key, active.saved_at = key, now
        self.memory.update_sub_mission(*self.scope, active.request_id,
                                       json.loads(json.dumps(self.progress_record(active), default=str)))

    def with_live_progress(self, record):
        """Enregistrement d'une sous-mission en cours complété de l'état vivant (phase, avancement, délai restant),
        sans aucune lecture du jeu."""
        active = self.active
        if active is None or record["status"] != "in_progress" or record["request_id"] != active.request_id:
            return record
        remaining = self.remaining(active)
        live = {**self.progress_record(active), "deadline_seconds": active.announce["deadline_seconds"],
                "next_poll_seconds": active.announce["next_poll_seconds"], "remaining_seconds": round(remaining, 1),
                "overdue": remaining <= 0, "elapsed_seconds": round(active.env.now() - active.started, 3)}
        return {**record, "result": live}

    def goal_performer(self, name, args, observation):
        """Un pas du but : requête durable ``<sous-mission>#<n>`` par le circuit des autres actions
        (``Engine.propose(..., internal=True)``, preuve persistée avant l'envoi, jamais renvoyé)."""
        active = self.active
        active.step_no += 1
        step_id = f"{active.request_id}#{active.step_no}"
        active.step_ids.append(step_id)
        action = {"name": name, "args": args}
        request = {"op": "goal_step", "mission_id": active.mission_id, "action": action,
                   "sub_mission": {"request_id": active.request_id, "step": active.step_no}}
        try:
            record = self.perform(step_id, request, observation, action, internal=True)
        except Uncertain as error:  # refus avant toute entrée (dimension, attente à réconcilier, verrou…)
            code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", None) or "precondition"
            return {"status": "refused", "reason": str(error), "code": code}
        result = record.get("result") or {}
        # Barre pleine (``hotbar_full``, QB2) : l'agent local choisit la case à libérer, ``hold_item`` repart avec
        # ``free_slot`` (borné par ``MAX_LOCAL_ATTEMPTS``, jamais la même case) ; sinon le refus est rendu au but.
        attempts = []
        while len(attempts) + 1 < self.MAX_LOCAL_ATTEMPTS and record["status"] != "uncertain":
            held = self.hotbar_full_retry(result, attempts, getattr(active.run, "objective", ""))
            if held is None:
                break
            attempts.append({"free_slot": held["action"]["args"]["free_slot"]})
            active.step_no += 1
            step_id = f"{active.request_id}#{active.step_no}"
            active.step_ids.append(step_id)
            retry = {**request, "action": held["action"], "attempt": len(attempts) + 1,
                     "sub_mission": {"request_id": active.request_id, "step": active.step_no}}
            try:
                record = self.delegate_hold(active.mission_id, step_id, retry, held)
            except Uncertain as error:
                code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", None) or "precondition"
                return {"status": "refused", "reason": str(error), "code": code}
            result = record.get("result") or {}
        step = {"status": "uncertain" if record["status"] == "uncertain" else result.get("status", "refused"),
                "reason": result.get("reason", ""), "code": result.get("code", "")}
        # Champs additifs du moteur s'ils existent : pose, refus structuré de la barre, cassage (``harvest``).
<<<<<<< 653dc0d9d499634ad53f5b5f61ec180ee8307db3
        for key in ("place", "hotbar", "break", "swim", "bucket"):
=======
        for key in ("place", "hotbar", "break", "swim", "boat", "fire"):
>>>>>>> 8c9f401c44e446d3c3f799a9a352793d449e0de1
            if isinstance(result.get(key), dict):
                step[key] = result[key]
        if isinstance(result.get("detail_code"), str):  # motif précis d'un refus du moteur (ajout)
            step["detail_code"] = result["detail_code"]
        return step

    def reconcile_goal_step(self):
        """Réconcilie le dernier pas du but par sa requête durable (``request_reconcile``) : une relecture, aucune
        entrée. Sert à remettre au sec un joueur dont le dernier pas de nage est resté incertain."""
        record = self.request_reconcile(self.active.step_ids[-1])
        result = record.get("result") or {}
        return {**result, "status": "uncertain" if record["status"] == "uncertain" else result.get("status", "refused")}

    def run_sub_mission_step(self):
        """Un pas borné de la sous-mission (appelé par la boucle à un seul fil, entre deux requêtes). F8, fichier
        d'arrêt et premier plan sont vérifiés avant chaque pas ; un arrêt interrompt le but sans entrée."""
        active = self.active
        if active is None:
            return None
        steps_before = active.step_no
        try:
            self.check_stop(active)
            report = active.run.step()
        except Stopped as error:
            report = active.run.abort("stopped", detail=str(error))
        except Exception as error:  # un pas ne doit jamais faire sortir la boucle du serveur
            # Un arrêt d'urgence qui remonte sous une autre forme (``ControlError`` d'une lecture) conclut
            # ``stopped`` si aucune entrée n'a pu partir pendant ce pas ; sinon rien n'est conclu à sa place.
            stop = self.check_stop(active, quiet=True) if active.step_no == steps_before else None
            if stop is not None:
                report = active.run.abort("stopped", detail=str(stop))
            else:
                report = active.run.abort("step_failed", status="uncertain",
                                          detail=f"{type(error).__name__}: {error}")
        if report is None:
            self.save_progress(active)
            return None
        return self.finish_sub_mission(active, report)

    @staticmethod
    def check_stop(active, quiet=False):
        """Arrêt d'urgence de l'environnement du but (sans entrée) : lève ``Stopped``, ou la rend avec ``quiet``
        (``None`` si aucun arrêt n'est levé, ou si l'environnement ne sait pas le dire)."""
        check = getattr(active.env, "check_stop", None)
        if check is None:
            return None
        try:
            check()
        except Stopped as error:
            if not quiet:
                raise
            return error
        except Exception:  # lecture de l'arrêt elle-même en échec : pas d'arrêt établi
            if not quiet:
                raise
        return None

    def keeps_serving_after_stop(self):
        """Vrai si le service doit rester ouvert après un arrêt d'urgence : une sous-mission est en cours ou a été
        conclue ``stopped`` (son compte rendu reste à rendre par ``request_status`` ou ``request_cancel``)."""
        return self.active is not None or self.stopped_sub_mission

    def finish_sub_mission(self, active, report):
        final = "cancelled" if report.reason in CANCEL_REASONS else FINAL_OF[report.status]
        if report.reason == "stopped":
            self.stopped_sub_mission = True
        result = {**self.progress_record(active, "uncertain" if final == "unverified" else final),
                  "reason": report.reason, "report": report.to_dict(), "finished_unix": self.memory.wall_clock()}
        result = json.loads(json.dumps(result, default=str))  # preuves du backend : jamais un refus de sérialisation
        try:
            self.memory.end_sub_mission(*self.scope, active.request_id, final, result)
        finally:
            self.active = None
        if report.reason == "focus_lost":
            self.note_focus_lost()
        return self.memory.get(*self.scope, active.request_id)

    def request_cancel(self, request_id):
        """Annule la sous-mission en cours à la frontière de pas (la boucle à un seul fil n'est jamais au milieu d'un
        pas quand elle sert une requête) : le menu encore ouvert par le but est fermé, de façon synchrone, par **un
        seul** ``close`` (chemin de ``close_on_block``, preuve ``close_on_cancel``) ; compte rendu partiel (pas faits,
        produits récupérés, cuisson mémorisée reprenable par ``resume``). Aucune entrée si un arrêt d'urgence est levé,
        si le menu est inconnu, si une pile est portée ou si la vue est celle du jeu. Une sous-mission déjà terminée est
        rendue telle quelle."""
        active = self.active
        if active is not None and active.request_id == request_id:
            stopped = self.emergency_stop or self.check_stop(active, quiet=True) is not None
            if not stopped:  # joueur dans l'eau : une demande de sortie d'abord (sans effet pour les autres buts)
                active.run.reach_shore()
            report = active.run.abort("cancelled", close_menu=not stopped, cancelled_at_step_boundary=True)
            return self.finish_sub_mission(active, report)
        record = self.memory.get(*self.scope, request_id)
        if record is None:
            raise Uncertain("Requête inconnue dans ce monde et cette dimension.")
        if record["status"] not in SUB_MISSION_STATES:
            raise Uncertain("Cette requête n'est pas une sous-mission asynchrone.")
        return record

    def end_service(self, reason="service_closed"):
        """Fin du service (entrée fermée, arrêt, erreur) : une sous-mission en cours est arrêtée à la frontière de pas,
        sans entrée ; elle reste reprenable (cuisson mémorisée)."""
        active = self.active
        if active is not None:
            self.finish_sub_mission(active, active.run.abort(reason))

    # -- recette (lecture seule, sans observation) -------------------------------------------------------------------

    def recipe(self, item, quantity=None):
        """Recettes connues du livre de la session pour ``item`` et nomenclature descendue pour ``quantity`` (1 par
        défaut), **sans observation ni entrée** : le stock n'est pas connu, la nomenclature part de zéro."""
        if not isinstance(item, str) or not item:
            raise Uncertain("item : identifiant d'objet attendu.")
        name = item if ":" in item else f"minecraft:{item}"
        if not ITEM.fullmatch(name):
            raise Uncertain("item : identifiant d'objet invalide.")
        if quantity is not None and (type(quantity) is not int or not 1 <= quantity <= 2304):
            raise Uncertain("quantity : entier de 1 à 2304 attendu.")
        if self.recipe_book is None:
            raise GoalRefused("Aucun livre de recettes sur ce backend.", "no_recipe_book")
        try:
            book = self.recipe_book()
        except Uncertain as error:
            raise GoalRefused(str(error), getattr(error, "code", "recipes_unreadable")) from error
        wanted = 1 if quantity is None else quantity
        crafts = [describe_recipe(book, recipe) for recipe in book.recipes_for(name)]
        smelting = [describe_recipe(book, recipe) for recipe in book.smelting_for(name)]
        smelts_into = [describe_recipe(book, recipe) for recipe in book.smelting_of(name)]
        try:
            bill = bill_of_materials(book, name, wanted, {}).public() if crafts else None
        except (Uncertain, PlanTooLarge) as error:
            bill = {"error": str(error)}
        return {"item": name, "quantity": quantity, "known": bool(crafts or smelting or smelts_into),
                "crafting": crafts, "smelting": smelting, "smelts_into": smelts_into, "bill_of_materials": bill,
                "observation": False}


def describe_recipe(book, recipe):
    """Description lisible d'une recette : identifiant, type, produit, ingrédients (alternatives résolues) et, pour une
    recette façonnée, la grille (indices dans ``ingredients``)."""
    entries, index = [], {}
    for cell in recipe.cells:
        if cell is not None and cell not in index:
            index[cell] = len(entries)
            entries.append({"alternatives": list(book.alternatives(cell)), "per_craft": 0})
    for cell in recipe.cells:
        if cell is not None:
            entries[index[cell]]["per_craft"] += 1
    description = {"id": recipe.id, "kind": recipe.kind, "result": recipe.result,
                   "result_count": recipe.result_count, "ingredients": entries}
    if recipe.kind == "shaped":
        description["shape"] = {"width": recipe.width, "height": recipe.height,
                                "cells": [None if cell is None else index[cell] for cell in recipe.cells]}
    if recipe.kind == "smelting":
        description["cooking_ticks"] = recipe.cooking_time
    return description


__all__ = ["ALWAYS", "ActiveSubMission", "OBSERVE", "SubMissionMixin", "describe_recipe"]
