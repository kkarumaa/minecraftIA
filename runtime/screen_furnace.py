"""Exécution de la cuisson au four du lot E8.3 : démarrer, suivre, récupérer (simulation seulement).

Couche de plateforme de ``minecraftia.smelting`` (qui décide et prouve, sans entrée), sur le circuit des lots de
``runtime/screen_batch.py`` (``Batch``, garde de l'exécuteur, preuve par lectures complètes distinctes, aucun renvoi) :

- ``run_smelt`` charge le combustible puis l'entrée par prises partielles (``run_split``, preuve tolérante à ce que le
  jeu change seul : allumage, cuisson), prouve le **démarrage** par une lecture distincte (flamme, flèche, combustible
  consommé, entrée de moins, sortie de plus) et mémorise la cuisson dans ``ScreenControl.smelt_job``. La réponse est
  immédiate (``in_progress``, durée annoncée, échéance) : **aucune attente** dans cette couche ;
- ``smelt_status`` lit sans cliquer l'état de la cuisson (un déplacement du pointeur au plus, aucun bouton) ;
- ``run_collect`` prend la sortie par **un** Maj + clic quand tout est cuit, ou quand l'échéance est passée
  (récupération partielle, écart signalé), et prouve par conservation que les produits sont dans l'inventaire. Jamais de
  récupération à l'aveugle : four vidé, modifié ou illisible, ou cuisson pas encore à l'échéance, refusent sans clic.

La cuisson mémorisée vit dans la session opérateur : ni mémoire SQLite, ni protocole, ni configuration.
"""

from __future__ import annotations

from runtime.screen_batch import Batch, BatchPending, _gate, learn_overflow, run_split

from minecraftia.crafting_actions import BatchResult, stock_of
from minecraftia.engine import Stopped
from minecraftia.menu_roles import FURNACE_INPUT
from minecraftia.screen_actions import Effect
from minecraftia.screen_input import InputRefused
from minecraftia.smelting import (
    assess_smelt,
    furnace_activity,
    job_from_plan,
    plan_collect,
    plan_smelt,
    verify_collect,
    verify_started,
)


def _now(control):
    return control.inputs.clock()


def _total(steps):
    return [sum(getattr(step, name) for step in steps) for name in ("clicks", "plans", "reads")]


def run_smelt(control, item, count, *, book, fuel=None):
    """Démarrer la cuisson de ``count`` exemplaires de ``item`` dans le four ouvert (voir ``smelting.plan_smelt``).
    Rend ``in_progress`` dès le démarrage prouvé ; refus sans clic, ou chargement non terminé (``load_incomplete``,
    ``suspended``…), sinon."""
    batch = Batch(control, "smelt")
    gate = _gate(control, batch)
    if gate is not None:
        return gate
    if control.smelt_job is not None:
        return batch.result("refused", "job_active", detail="Une cuisson est déjà mémorisée : smelt_status, collect "
                                                              "ou smelt_forget.", job=control.smelt_job.to_dict())
    try:
        read, view = batch.read_parked()
        plan = plan_smelt(view, item, count, book=book, fuel=fuel, stacks=control.stacks)
    except Stopped:
        raise
    except InputRefused as error:
        return batch.refused(error)
    control._journal("decision", "smelt", "smelt_planned",
                     f"{plan.requested} x {plan.item} ({plan.count} en tout) vers {plan.product}, combustible "
                     f"{plan.fuel_added} x {plan.fuel}, {len(plan.clicks)} clics, {plan.duration:.0f} s annoncées",
                     act=True, read_seq=read.observation.seq)
    results, started = [], None
    for number, step in enumerate(plan.steps):
        outcome = run_split(control, step.source, step.quantity, step.destinations, furnace=True)
        results.append(outcome)
        if outcome.status != "done":
            clicks, plans, reads = _total(results)
            result = BatchResult("load_incomplete" if outcome.status in ("refused", "restored", "absent")
                                 else outcome.status, outcome.reason, "smelt", outcome.effect, clicks, plans, reads,
                                 outcome.detail, {"step": number, "steps": len(plan.steps), "step_status":
                                                  outcome.status, "job": None})
            control.last_batch = result
            return result
        if started is None and step.destinations == (FURNACE_INPUT,) and control.last_input is not None:
            started = control.last_input.ended_at  # le premier chargement de l'entrée : début de la cuisson
    verdict, _, last = batch.prove(lambda v: verify_started(plan, v))
    clicks, plans, reads = (sum(v) for v in zip(_total(results), (batch.clicks, batch.plans, batch.reads),
                                                strict=True))
    if last is None:
        result = BatchResult("unresolved", verdict.code, "smelt", None, clicks, plans, reads, verdict.detail,
                             {"job": None, "loaded": _loaded(plan)})
        control.last_batch = result
        return result
    start = started if started is not None else _now(control)
    job = job_from_plan(plan, start)
    data = {"loaded": _loaded(plan), "expected_output": {"item": plan.product, "quantity": plan.expected_output},
            "duration_seconds": plan.duration, "cooking_ticks": plan.cooking_ticks,
            "deadline_in_seconds": round(max(0.0, job.deadline - _now(control)), 3), "job": job.to_dict(_now(control)),
            "activity": furnace_activity(last)}
    if verdict.effect is Effect.EXPECTED:
        job.confirmed = True
        control.smelt_job = job
        data["job"] = job.to_dict(_now(control))
        result = BatchResult("in_progress", "smelt_started", "smelt", verdict.effect.value, clicks, plans, reads,
                             verdict.detail, data)
        control.last_batch = result
        return result
    # Chargé comme prévu mais démarrage non prouvé : la cuisson est mémorisée (non confirmée) ; sinon, aucune.
    control.smelt_job = job if verdict.code == "start_unconfirmed" else None
    control._suspend("smelt", verdict.code, verdict.detail)
    data["job"] = control.smelt_job.to_dict(_now(control)) if control.smelt_job is not None else None
    result = BatchResult("suspended", verdict.code, "smelt", verdict.effect.value, clicks, plans, reads,
                         verdict.detail, data)
    control.last_batch = result
    return result


def _loaded(plan):
    return {"input": {"item": plan.item, "added": plan.requested, "total": plan.count},
            "fuel": {"item": plan.fuel, "added": plan.fuel_added, "total": plan.fuel_slot_total}}


def smelt_status(control):
    """État de la cuisson mémorisée, par une lecture (aucun clic). Rend ``cooking``, ``complete``, ``late``,
    ``modified``, ``unreadable`` ou ``finished`` ; ``refused`` sans cuisson mémorisée."""
    batch = Batch(control, "smelt_status")
    job = control.smelt_job
    if job is None:
        return batch.result("refused", "no_job", detail="Aucune cuisson mémorisée.")
    try:
        read, view = batch.read_parked()
    except Stopped:
        raise
    except InputRefused as error:
        return batch.result("unresolved", error.code, detail=str(error), job=job.to_dict(_now(control)))
    now = _now(control)
    state = assess_smelt(job, view, now)
    if not job.confirmed and state.phase in ("cooking", "complete", "late") and (
            state.flame or state.progress or state.output or state.input < job.count):
        job.confirmed = True  # un indice de travail lu après coup confirme le démarrage
    control._journal("verification", "smelt_status", state.reason, state.detail, read_seq=read.observation.seq)
    return batch.result(state.phase, state.reason, detail=state.detail, job=job.to_dict(now), state=state.to_dict())


def forget_smelt(control):
    """Oublie la cuisson mémorisée (décision de l'opérateur ; aucune entrée, aucune lecture)."""
    job, control.smelt_job = control.smelt_job, None
    control._journal("resumed", "smelt", "job_forgotten", "Cuisson mémorisée oubliée." if job else "Aucune cuisson.")
    return {"status": "info" if job else "refused", "reason": "job_forgotten" if job else "no_job"}


def apply_collect(control, plan, view):
    """Met à jour la cuisson mémorisée après une récupération prouvée ; l'efface si tout est récupéré. Rend le nombre
    de produits arrivés dans l'inventaire."""
    job = control.smelt_job
    before, _ = stock_of(plan.before, plan.kind)
    after, _ = stock_of(view.contents, plan.kind)
    gained = after[plan.product] - before[plan.product]
    if job is None or job.product != plan.product:
        return gained
    from_base = min(job.base, gained)
    job.base -= from_base
    job.collected += (gained - from_base) // job.result_count
    if assess_smelt(job, view, _now(control)).phase == "finished":
        control.smelt_job = None
    return gained


def run_collect(control):
    """Récupérer la sortie du four par un Maj + clic (borné à un clic), si tout est cuit ou si l'échéance est passée.
    Preuve par conservation (``smelting.verify_collect``) ; rend ``done``, ``partial`` (écart : cuisson plus lente,
    combustible épuisé : le reste de la cuisson reste mémorisé), ``refused`` (aucun clic) ou l'issue d'un échec."""
    batch = Batch(control, "collect")
    gate = _gate(control, batch)
    if gate is not None:
        return gate
    job = control.smelt_job
    if job is None:
        return batch.result("refused", "no_job", detail="Aucune cuisson mémorisée.")
    state = None
    try:
        read, view = batch.read_parked()
        state = assess_smelt(job, view, _now(control))
        plan = plan_collect(job, view, state, stacks=control.stacks)
    except Stopped:
        raise
    except InputRefused as error:
        result = batch.refused(error)
        result.data["job"] = job.to_dict(_now(control))
        if state is not None:
            result.data["state"] = state.to_dict()
        return result
    control._journal("decision", "collect", "collect_planned",
                     f"{plan.quantity} x {plan.product} dans la sortie ({state.reason})", act=True,
                     read_seq=read.observation.seq)
    control.batch_pending = BatchPending("collect", plan)
    try:
        error = batch.play(read, (plan.take,))
    except Stopped:
        raise
    except InputRefused as refused:
        if getattr(refused, "emitted", False):
            raise
        control.batch_pending = None
        return batch.refused(refused)
    verdict, read, view = batch.prove(lambda v: verify_collect(plan, v.contents, v.cursor_empty))
    interrupted = error.code if error is not None else None
    if verdict.effect is Effect.EXPECTED:
        control.batch_pending = None
        gained = apply_collect(control, plan, view)
        learn_overflow(control, plan.kind, plan.before, view.contents)
        left = control.smelt_job is not None
        data = {"collected": gained, "item": plan.product, "interrupted": interrupted, "state": state.to_dict(),
                "job": control.smelt_job.to_dict(_now(control)) if left else None}
        if left:
            data["anomaly"] = state.reason
        return batch.result("partial" if left else "done", state.reason if left else verdict.code,
                            effect=verdict.effect.value, detail=verdict.detail, **data)
    if read is None:
        return batch.result("unresolved", verdict.code, detail=verdict.detail)
    control._suspend("collect", verdict.code, verdict.detail)
    return batch.result("absent" if verdict.effect is Effect.ABSENT else "suspended", verdict.code,
                        effect=verdict.effect.value, detail=verdict.detail)


__all__ = ["apply_collect", "forget_smelt", "run_collect", "run_smelt", "smelt_status"]
