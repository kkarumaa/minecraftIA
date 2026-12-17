"""Cuisson au four (lot E8.3, docs/fabrication-cuisson.md D5) : logique pure, sans entrée ni lecture d'écran.

Ce module décide à partir du **contenu lu** des cases du four (``crafting_actions.MenuView``) :

- ``plan_smelt`` : charger l'entrée et le combustible d'une cuisson, refus sans clic au moindre doute (four chargé
  de façon incompatible, ingrédient ou combustible insuffisant ou non identifié, place insuffisante pour les produits,
  plus d'une pile) ;
- ``verify_furnace_split`` : preuve d'une prise partielle vers le four, qui tolère ce que le **jeu** change seul
  (allumage : un combustible consommé ; cuisson : une entrée de moins, une sortie de plus) ;
- ``verify_started`` : preuve que la cuisson a démarré (flamme, flèche, combustible consommé, entrée ou sortie) ;
- ``assess_smelt`` : état d'une cuisson mémorisée (``SmeltJob``) d'après une lecture, sans aucune entrée ;
- ``plan_collect`` et ``verify_collect`` : la prise de la sortie par Maj + clic et sa preuve par conservation.

Le temps annoncé est théorique (``crafting_plan.cook_duration``). Une cuisson mémorisée vit dans la session
opérateur, jamais dans la mémoire du monde ni dans le protocole. Le module n'importe jamais ``runtime/``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .crafting_actions import (
    LEFT,
    MAX_UNREAD_SLOTS,
    Click,
    compare,
    plan_split,
    player_slots,
    refuse,
    stack_cap,
    stock_of,
)
from .crafting_plan import FUEL_TICKS, cook_duration, fuel_needed, fuel_options, room_for
from .menu_roles import FURNACE_FUEL, FURNACE_INPUT, FURNACE_OUTPUT
from .recipes import DEFAULT_COOKING_TIME
from .screen_actions import Effect, EffectCheck, Next
from .screen_observation import Interface
from .state import Uncertain

SMELT_MAX = 64  # objets au plus par cuisson : une pile, un four (plusieurs passes ou fours : hors périmètre)
FURNACE_SLOTS = (FURNACE_INPUT, FURNACE_FUEL, FURNACE_OUTPUT)
# Combustibles écartés du choix automatique : le seau de lave laisse un seau dans la case du combustible.
NOT_AUTOMATIC = frozenset({"minecraft:lava_bucket"})
# Marge sur l'échéance annoncée avant de parler d'une cuisson plus lente (s) : la durée est théorique (à mesurer).
LATE_GRACE = 2.0


def _free(state, kind):
    return sum(1 for i in player_slots(kind, len(state)) if state[i] is None)


def _partial(state, kind):
    held = {}
    for i in player_slots(kind, len(state)):
        if state[i]:
            held.setdefault(state[i][0], []).append(state[i][1])
    return held


@dataclass(frozen=True)
class SmeltPlan:
    """Cuisson préparée. ``steps`` : prises partielles à jouer dans l'ordre (``SplitPlan`` : le combustible, puis
    l'entrée) ; ``expected`` : contenu attendu après le chargement ; ``count`` : objets à cuire **en tout** dans le four
    après chargement (entrée déjà présente comprise) ; ``requested`` : objets ajoutés ; ``expected_output`` : quantité
    de produits dans la sortie à la fin (sortie déjà présente comprise)."""

    item: str
    product: str
    recipe_id: str
    count: int
    requested: int
    result_count: int
    cooking_ticks: int
    duration: float
    fuel: str
    fuel_added: int
    fuel_slot_total: int
    input_before: int
    output_before: int
    expected_output: int
    steps: tuple
    before: tuple
    expected: tuple
    version: str | None = None

    @property
    def clicks(self):
        return tuple(click for step in self.steps for click in step.clicks)


def _recipe_for(book, item, count, contents, kind):
    """``(recette, objet à cuire, nombre d'objets à cuire)`` pour ``item`` : d'abord comme **ingrédient**
    (``smelting_of``), sinon comme **produit** (``smelting_for`` : l'ingrédient le mieux approvisionné du stock lu)."""
    recipes = book.smelting_of(item)
    if recipes:
        return recipes[0], item, count
    produced = book.smelting_for(item)
    if not produced:
        raise refuse("recipe_unknown", f"Aucune recette de cuisson pour {item} (ingrédient ni produit).")
    stock, _ = stock_of(contents, kind)
    best = None
    for recipe in produced:
        need = -(-count // recipe.result_count)
        for candidate in book.alternatives(recipe.cells[0]):
            key = (-(stock[candidate] >= need), -stock[candidate], recipe.id, candidate)
            if best is None or key < best[0]:
                best = (key, recipe, candidate, need)
    if best is None:
        raise refuse("recipe_unknown", f"Aucun ingrédient connu pour cuire {item}.")
    return best[1], best[2], best[3]


def plan_smelt(view, item, count, *, book, fuel=None, stacks=None):
    """Préparer la cuisson de ``count`` exemplaires de ``item`` dans le four ouvert (``view`` : ``MenuView`` garée).

    ``item`` est l'objet **à cuire** (fer brut) ; à défaut de recette qui le cuise, l'objet **produit** (lingot de fer)
    et ``count`` produits sont visés. ``fuel`` : combustible imposé (sinon un combustible de l'inventaire qui couvre
    le besoin, la perte de combustion la plus petite d'abord). Refus sans clic (``InputRefused``) : interface autre
    que le four, curseur non vide, quantité invalide ou au-dessus d'une pile (``batch_too_large``), recette inconnue,
    four illisible ou chargé d'un autre objet (entrée, sortie), combustible inconnu, imposé non pris en charge ou
    d'un autre objet que celui de la case, ingrédient ou combustible insuffisant ou non identifié, pile trop petite
    pour le chargement, place insuffisante pour les produits."""
    kind, contents = view.kind, view.contents
    if kind is not Interface.FURNACE:
        raise refuse("interface_not_furnace", "La cuisson exige un four ouvert (confirmé par l'écran).")
    if view.cursor_empty is not True:
        raise refuse("cursor_not_empty", "Curseur non vide ou non prouvé vide : aucun clic.")
    if type(count) is not int or count < 1:
        raise refuse("invalid_quantity", "Quantité entière positive attendue.")
    if count > SMELT_MAX:
        error = refuse("batch_too_large", f"{count} objets : une cuisson ne dépasse pas une pile ({SMELT_MAX}) ; "
                                          "plusieurs passes ou plusieurs fours sont hors périmètre.")
        error.cap = SMELT_MAX
        raise error
    for slot in FURNACE_SLOTS:
        if contents[slot] is False:
            raise refuse("furnace_unreadable", f"Case {slot} du four non lue : aucun clic.")
    recipe, source, need = _recipe_for(book, item, count, contents, kind)
    ticks = recipe.cooking_time or DEFAULT_COOKING_TIME
    product = recipe.result
    input_cell, fuel_cell, output_cell = contents[FURNACE_INPUT], contents[FURNACE_FUEL], contents[FURNACE_OUTPUT]
    if input_cell is not None and input_cell[0] != source:
        raise refuse("furnace_input_other_item", f"L'entrée du four porte {input_cell[0]} : aucun clic.")
    if output_cell is not None and output_cell[0] != product:
        raise refuse("furnace_output_other_item", f"La sortie du four porte {output_cell[0]} : aucun clic.")
    input_before = input_cell[1] if input_cell else 0
    output_before = output_cell[1] if output_cell else 0
    stock, unknown = stock_of(contents, kind)
    if stock[source] < need:
        raise refuse("ingredient_unidentified" if unknown else "ingredients_insufficient",
                     f"{source} : {need} nécessaires, {stock[source]} lus"
                     + (f" ({unknown} case(s) du joueur non lue(s))." if unknown else "."))
    cap = stack_cap(source, contents, view.version, stacks)
    if cap is None or input_before + need > min(cap, SMELT_MAX):
        error = refuse("batch_too_large", f"{input_before + need} objets en entrée : au-delà d'une pile "
                                          f"({cap if cap is not None else 'taille inconnue'}).")
        error.cap = cap
        raise error
    total = input_before + need
    remaining = Counter(stock)
    remaining[source] -= need
    fuel_item, fuel_added = _choose_fuel(contents, fuel, fuel_cell, remaining, unknown, total, ticks, view)
    fuel_have = fuel_cell[1] if fuel_cell else 0
    steps, state = [], contents
    for slot, wanted, amount in ((FURNACE_FUEL, fuel_item, fuel_added), (FURNACE_INPUT, source, need)):
        left = amount
        for src in sorted((i for i in player_slots(kind, len(state)) if state[i] and state[i][0] == wanted),
                          key=lambda i: (-state[i][1], i)):
            if not left:
                break
            take = min(state[src][1], left)
            step = plan_split(state, src, take, (slot,), kind=kind, version=view.version, stacks=stacks)
            steps.append(step)
            state, left = step.expected, left - take
        if left:
            raise refuse("ingredients_insufficient", f"Stock insuffisant pour {wanted} (piles trop morcelées).")
    expected_output = output_before + total * recipe.result_count
    free, partial = _free(state, kind), _partial(state, kind)
    room = room_for({product: expected_output}, view.version, free, partial=partial, stacks=stacks)
    if stacks is None and not room.fits and room.slots_needed is None:
        # taille de pile non qualifiée : borne sûre (une case par objet)
        room = type(room)(expected_output <= free, expected_output, free,
                          "" if expected_output <= free else f"{expected_output} cases au plus nécessaires (taille "
                                                             f"de pile inconnue), {free} libres")
    if not room.fits:
        raise refuse("room_insufficient", "Place insuffisante pour récupérer les produits : " + room.reason + ".")
    return SmeltPlan(source, product, recipe.id, total, need, recipe.result_count, ticks,
                     cook_duration(total, 1, ticks).seconds, fuel_item, fuel_added, fuel_have + fuel_added,
                     input_before, output_before, expected_output, tuple(steps), contents, tuple(state),
                     view.version)


def _choose_fuel(contents, fuel, fuel_cell, remaining, unknown, total, ticks, view):
    """``(combustible, nombre à charger)`` ; ``InputRefused`` si aucun ne convient."""
    if fuel is not None and (fuel not in FUEL_TICKS or fuel in NOT_AUTOMATIC):
        raise refuse("fuel_not_supported", f"{fuel} n'est pas un combustible pris en charge (table de combustibles).")
    if fuel_cell is not None:
        held, have = fuel_cell
        if held not in FUEL_TICKS or held in NOT_AUTOMATIC:
            raise refuse("fuel_not_known", f"La case du combustible porte {held}, hors de la table : aucun clic.")
        if fuel is not None and fuel != held:
            raise refuse("fuel_incompatible", f"La case du combustible porte {held}, pas {fuel} : aucun clic.")
        required = fuel_needed(total, held, ticks)
        extra = max(0, required - have)
        if extra > remaining[held]:
            raise refuse("fuel_insufficient", f"{held} : {required} nécessaires, {have} dans le four et "
                                              f"{remaining[held]} dans l'inventaire.")
        cap = stack_cap(held, contents, view.version)
        if extra and (cap is None or have + extra > cap):
            raise refuse("fuel_slot_full", f"{held} : {have + extra} dans la case, au-delà d'une pile.")
        return held, extra
    candidates = [fuel] if fuel is not None else sorted(i for i, n in remaining.items()
                                                        if n > 0 and i in FUEL_TICKS and i not in NOT_AUTOMATIC)
    if not candidates:
        raise refuse("fuel_unidentified" if unknown else "fuel_insufficient",
                     "Aucun combustible connu dans l'inventaire" + (f" ({unknown} case(s) non lue(s))." if unknown
                                                                     else "."))
    for option in fuel_options(total, dict(remaining), ticks, candidates):
        if option.covered:
            cap = stack_cap(option.item, contents, view.version)
            if cap is None or option.count > cap:
                raise refuse("fuel_slot_full", f"{option.item} : {option.count} à charger, au-delà d'une pile.")
            return option.item, option.count
    raise refuse("fuel_unidentified" if unknown else "fuel_insufficient",
                 f"Combustible insuffisant pour {total} objets ({', '.join(candidates[:3])}).")


# ---------------------------------------------------------------------------------------------------
# Preuves
# ---------------------------------------------------------------------------------------------------

def _count(cell):
    return cell[1] if cell else 0


def _furnace_matches(target, actual):
    """Vrai si ``actual`` est ``target`` à ce que le **jeu** change seul près : un combustible consommé (allumage ou
    cuisson : jamais de combustible en plus, et seulement s'il y a une entrée), et k entrées de moins pour k produits de
    plus dans la sortie (un produit par objet cuit, comme toute cuisson vanilla). Les autres cases sont égales."""
    if len(target) != len(actual):
        return False
    others = [i for i in range(len(target)) if i not in FURNACE_SLOTS]
    diffs, _ = compare(tuple(target[i] for i in others), tuple(actual[i] for i in others))
    if diffs:
        return False
    (t_in, t_fuel, t_out), (a_in, a_fuel, a_out) = ([x[s] for s in FURNACE_SLOTS] for x in (target, actual))
    if False in (t_in, t_fuel, t_out, a_in, a_fuel, a_out):
        return False
    cooked = _count(a_out) - _count(t_out)
    if cooked < 0 or (a_out and t_out and a_out[0] != t_out[0]):
        return False
    if (a_in and not t_in) or (a_in and t_in and a_in[0] != t_in[0]) or _count(t_in) - _count(a_in) != cooked:
        return False
    if (a_fuel and not t_fuel) or (a_fuel and t_fuel and a_fuel[0] != t_fuel[0]):
        return False
    drop = _count(t_fuel) - _count(a_fuel)
    return drop >= 0 and (drop == 0 or t_in is not None)


def verify_furnace_split(plan, actual, cursor_empty):
    """Preuve d'une prise partielle vers le four (``SplitPlan``) : comme ``crafting_actions.verify_split``, mais les
    cases d'entrée, de combustible et de sortie peuvent avoir changé **du fait du jeu** (allumage, cuisson)."""
    if len(actual) != len(plan.before):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    _, unread = compare(plan.expected, actual, plan.ignored)
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    if cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    if cursor_empty is True and _furnace_matches(plan.expected, actual):
        return EffectCheck(Effect.EXPECTED, "split_done", f"{plan.total} x {plan.item} déplacés comme prévu.",
                           Next.CONTINUE)
    if cursor_empty is True and _furnace_matches(plan.before, actual):
        return EffectCheck(Effect.ABSENT, "split_absent", "L'état d'avant le lot est relu : rien n'a été déplacé.",
                           Next.REREAD)
    if cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state", "Cases différentes de l'attendu. Aucun renvoi : suspendre.",
                       Next.SUSPEND)


def furnace_same_state(target, actual, cursor_empty, code, ignored=()):
    """``EffectCheck`` : ``actual`` égal à ``target`` (à ce que le jeu change seul près) et curseur vide."""
    _, unread = compare(target, actual, ignored)
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Trop de cases non lues : relire.", Next.REREAD)
    if cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    if cursor_empty is True and _furnace_matches(target, actual):
        return EffectCheck(Effect.EXPECTED, code, "État attendu relu.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state", "Cases différentes.", Next.SUSPEND)


def furnace_activity(view):
    """Indices que le four travaille d'après une lecture : ``{"flame", "arrow"}`` (vrai si non nul)."""
    return {"flame": bool(view.flame), "arrow": bool(view.progress)}


def verify_started(plan, view):
    """Preuve que la cuisson de ``plan`` a démarré, sur une lecture distincte curseur garé : l'entrée et le combustible
    portent ce qui est prévu (à ce que le jeu change seul près), et au moins un indice de travail est lu (flamme ou
    flèche non nulle, combustible consommé, entrée de moins, sortie de plus). Sinon ambigu (relire, puis suspendre)."""
    actual = view.contents
    if len(actual) != len(plan.expected):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    if view.cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    _, unread = compare(plan.expected, actual)
    if len(unread) > MAX_UNREAD_SLOTS or any(actual[i] is False for i in FURNACE_SLOTS):
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Four ou cases non lues : relire.", Next.REREAD)
    if view.cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    if not _furnace_matches(plan.expected, actual):
        return EffectCheck(Effect.AMBIGUOUS, "load_mismatch", "Le four ne porte pas ce qui est prévu.", Next.SUSPEND)
    evidence = [name for name, on in furnace_activity(view).items() if on]
    expected = plan.expected
    if actual[FURNACE_FUEL] != expected[FURNACE_FUEL]:
        evidence.append("fuel_consumed")
    if actual[FURNACE_INPUT] != expected[FURNACE_INPUT]:
        evidence.append("input_decreased")
    if actual[FURNACE_OUTPUT] != expected[FURNACE_OUTPUT]:
        evidence.append("output_increased")
    if evidence:
        return EffectCheck(Effect.EXPECTED, "smelt_started", "Cuisson démarrée : " + ", ".join(evidence) + ".",
                           Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "start_unconfirmed",
                       "Le four est chargé comme prévu mais aucun indice de cuisson (flamme, flèche, combustible "
                       "consommé) n'est lu.", Next.REREAD)


# ---------------------------------------------------------------------------------------------------
# Cuisson mémorisée, suivi et récupération
# ---------------------------------------------------------------------------------------------------

@dataclass
class SmeltJob:
    """Cuisson en cours, mémorisée par la session opérateur (jamais dans la mémoire SQLite ni dans le protocole).

    ``count`` : objets à cuire en tout (entrée déjà présente comprise) ; ``base`` : produits déjà dans la sortie avant
    la cuisson, tant qu'ils n'ont pas été pris ; ``collected`` : objets cuits déjà récupérés. Invariant lu :
    ``entrée + (sortie - base) + collected == count``. ``started`` et ``deadline`` : horloge monotone de la session
    (s). ``confirmed`` : le démarrage a été prouvé."""

    item: str
    product: str
    recipe_id: str
    count: int
    requested: int
    result_count: int
    cooking_ticks: int
    fuel: str
    fuel_loaded: int
    base: int
    started: float
    duration: float
    deadline: float
    confirmed: bool = False
    collected: int = 0
    furnace: object = None
    notes: list = field(default_factory=list)

    @property
    def expected_output(self):
        return self.base + (self.count - self.collected) * self.result_count

    def to_dict(self, now=None):
        data = {"item": self.item, "product": self.product, "recipe": self.recipe_id, "count": self.count,
                "requested": self.requested, "cooking_ticks": self.cooking_ticks, "fuel": self.fuel,
                "fuel_loaded": self.fuel_loaded, "duration_seconds": self.duration, "confirmed": self.confirmed,
                "collected": self.collected, "expected_output": self.expected_output}
        if now is not None:
            data["elapsed_seconds"] = round(max(0.0, now - self.started), 3)
            data["remaining_seconds"] = round(max(0.0, self.deadline - now), 3)
        return data


def job_from_plan(plan, now, furnace=None):
    return SmeltJob(plan.item, plan.product, plan.recipe_id, plan.count, plan.requested, plan.result_count,
                    plan.cooking_ticks, plan.fuel, plan.fuel_added, plan.output_before, now, plan.duration,
                    now + plan.duration, furnace=furnace)


def job_snapshot(job, now, wall):
    """Cuisson mémorisée sérialisable en JSON, **en heure murale** (E8.5 lot 2) : ``now`` (horloge monotone de la
    session) et ``wall`` (heure Unix) à l'instant de l'appel fixent ``started_unix`` ; l'échéance en est déduite. Sert
    à reprendre la cuisson après un redémarrage du serveur, où l'horloge monotone n'est plus comparable."""
    return {"item": job.item, "product": job.product, "recipe_id": job.recipe_id, "count": job.count,
            "requested": job.requested, "result_count": job.result_count, "cooking_ticks": job.cooking_ticks,
            "fuel": job.fuel, "fuel_loaded": job.fuel_loaded, "base": job.base, "duration": job.duration,
            "confirmed": job.confirmed, "collected": job.collected,
            "started_unix": wall - max(0.0, now - job.started)}


def job_restore(data, now, wall):
    """``SmeltJob`` d'un instantané de ``job_snapshot`` rapporté à l'horloge monotone courante ``now`` (``wall`` : heure
    Unix actuelle). L'échéance est celle du four **réel** : la lecture du four (``assess_smelt``) conclut, jamais
    l'heure seule. ``Uncertain`` si l'instantané est incomplet."""
    try:
        started = now - max(0.0, wall - float(data["started_unix"]))
        job = SmeltJob(str(data["item"]), str(data["product"]), str(data["recipe_id"]), int(data["count"]),
                       int(data["requested"]), int(data["result_count"]), int(data["cooking_ticks"]),
                       str(data["fuel"]), int(data["fuel_loaded"]), int(data["base"]), started,
                       float(data["duration"]), started + float(data["duration"]),
                       confirmed=bool(data.get("confirmed", True)), collected=int(data.get("collected", 0)))
    except (KeyError, TypeError, ValueError) as error:
        raise Uncertain("Instantané de cuisson incomplet ou invalide.") from error
    return job


@dataclass(frozen=True)
class SmeltState:
    """État d'une cuisson d'après une lecture. ``phase`` : ``cooking``, ``complete`` (tout est cuit, à récupérer),
    ``finished`` (tout est récupéré), ``late`` (échéance passée, cuisson inachevée : ``reason`` ``slower`` ou
    ``fuel_exhausted``), ``modified`` (four vidé ou modifié de l'extérieur) ou ``unreadable``. ``take`` : produits
    qu'une récupération prendrait (0 : aucun)."""

    phase: str
    reason: str
    detail: str
    take: int = 0
    input: int = 0
    output: int = 0
    fuel: int = 0
    progress: float | None = None
    flame: float | None = None
    remaining: float = 0.0
    elapsed: float = 0.0

    def to_dict(self):
        return {"phase": self.phase, "reason": self.reason, "detail": self.detail, "take": self.take,
                "input": self.input, "output": self.output, "fuel": self.fuel, "progress": self.progress,
                "flame": self.flame, "remaining_seconds": round(self.remaining, 3),
                "elapsed_seconds": round(self.elapsed, 3)}


def assess_smelt(job, view, now):
    """Lecture seule : où en est la cuisson ``job`` d'après ``view`` (four ouvert, curseur garé) à l'instant ``now`` ?
    Jamais de clic ; ne rend ``complete`` ou une prise (``take`` > 0) que si l'objet de la sortie est celui prévu (D1)
    et si la **conservation** tient (entrée restante + produits cuits + produits récupérés = objets à cuire)."""
    elapsed, remaining = max(0.0, now - job.started), job.deadline - now
    base = {"progress": view.progress, "flame": view.flame, "elapsed": elapsed, "remaining": max(0.0, remaining)}
    if view.kind is not Interface.FURNACE or len(view.contents) <= max(FURNACE_SLOTS):
        return SmeltState("unreadable", "not_furnace", "Le menu lu n'est pas un four.", **base)
    cells = [view.contents[slot] for slot in FURNACE_SLOTS]
    if any(cell is False for cell in cells):
        return SmeltState("unreadable", "furnace_unreadable", "Une case du four n'est pas lue.", **base)
    cell_in, cell_fuel, cell_out = cells
    counts = {"input": cell_in[1] if cell_in else 0, "output": cell_out[1] if cell_out else 0,
              "fuel": cell_fuel[1] if cell_fuel else 0}
    base.update(counts)
    if cell_in is not None and cell_in[0] != job.item:
        return SmeltState("modified", "input_other_item", f"L'entrée du four porte {cell_in[0]} (prévu "
                                                          f"{job.item}).", **base)
    if cell_out is not None and cell_out[0] != job.product:
        return SmeltState("modified", "output_other_item", f"La sortie du four porte {cell_out[0]} (prévu "
                                                           f"{job.product}).", **base)
    if cell_fuel is not None and cell_fuel[0] != job.fuel:
        return SmeltState("modified", "fuel_other_item", f"Le combustible du four est {cell_fuel[0]} (prévu "
                                                         f"{job.fuel}).", **base)
    cooked = counts["output"] - job.base  # produits sortis de cette cuisson, encore dans la sortie
    done = cooked // job.result_count + job.collected
    if cooked < 0 or cooked % job.result_count or counts["input"] + done != job.count:
        empty = counts["input"] == 0 and counts["output"] == 0
        return SmeltState("modified", "furnace_emptied" if empty else "furnace_modified",
                          ("Le four est vide : vidé de l'extérieur ?" if empty else
                           f"Conservation rompue : entrée {counts['input']}, sortie {counts['output']}, déjà "
                           f"récupéré {job.collected}, à cuire {job.count}, sortie d'avant {job.base}."), **base)
    left = counts["input"]
    if left == 0:
        if counts["output"] == 0:
            return SmeltState("finished", "all_collected", "Tout est récupéré.", **base)
        return SmeltState("complete", "all_cooked", "Tout est cuit : la sortie est à récupérer.",
                          take=counts["output"], **base)
    if remaining >= -LATE_GRACE:
        text = f"échéance dans {remaining:.1f} s" if remaining >= 0 else "l'échéance est à peine passée"
        return SmeltState("cooking", "in_progress", f"{left} objet(s) restent à cuire ; {text}.", **base)
    lit = bool(view.flame) or bool(view.progress)
    stalled = counts["fuel"] == 0 and not lit
    text = ("Le combustible est épuisé avant la fin." if stalled
            else "La cuisson est plus lente que la durée annoncée.")
    return SmeltState("late", "fuel_exhausted" if stalled else "slower", f"{text} {left} objet(s) restent à cuire.",
                      take=counts["output"], **base)


@dataclass(frozen=True)
class CollectPlan:
    """Récupération de la sortie : ``take`` (Maj + clic gauche sur la sortie), ``before`` (contenu à la lecture),
    ``product``, ``quantity`` (sortie lue), ``input_before``, ``base`` (produits déjà présents avant la cuisson)."""

    product: str
    quantity: int
    input_before: int
    base: int
    before: tuple
    take: Click
    result_count: int = 1
    kind: Interface = Interface.FURNACE


def plan_collect(job, view, state, *, stacks=None):
    """Préparer la prise de la sortie. Refus sans clic (``InputRefused``) : cuisson non récupérable maintenant
    (``not_ready`` avec le temps restant, ``modified``…), curseur non vide, place insuffisante."""
    if view.cursor_empty is not True:
        raise refuse("cursor_not_empty", "Curseur non vide ou non prouvé vide : aucun clic.")
    if state.phase in ("unreadable", "modified"):
        raise refuse(state.reason, state.detail + " Aucune récupération à l'aveugle.")
    if state.phase == "finished":
        raise refuse("nothing_to_collect", state.detail)
    if state.phase == "cooking":
        raise refuse("not_ready", f"{state.detail} La sortie n'est pas prise avant l'échéance.")
    if state.take < 1:
        raise refuse("output_empty", "La sortie est vide : rien à récupérer.")
    free, partial = _free(view.contents, view.kind), _partial(view.contents, view.kind)
    room = room_for({job.product: state.output}, view.version, free, partial=partial, stacks=stacks)
    if stacks is None and not room.fits and room.slots_needed is None:
        room = type(room)(state.output <= free, state.output, free,
                          "" if state.output <= free else f"{state.output} cases au plus nécessaires (taille de pile "
                                                          f"inconnue), {free} libres")
    if not room.fits:
        raise refuse("room_insufficient", "Place insuffisante pour la sortie : " + room.reason + ".")
    return CollectPlan(job.product, state.output, state.input, job.base, view.contents,
                       Click(FURNACE_OUTPUT, LEFT, True), job.result_count)


def verify_collect(plan, actual, cursor_empty):
    """Preuve de la récupération sur une lecture distincte curseur garé, par conservation des produits : le gain du
    joueur ``g`` plus la sortie restante égale la sortie lue avant le clic plus les objets cuits depuis (entrée de
    moins) ; les autres objets du joueur, inchangés ; curseur vide. Rien pris : absent (jamais renvoyé)."""
    if len(actual) != len(plan.before):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    cells = [actual[slot] for slot in FURNACE_SLOTS]
    if any(cell is False for cell in cells) or cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Four ou curseur illisible : relire.", Next.REREAD)
    if cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    cell_in, cell_fuel, cell_out = cells
    before_stock, before_unknown = stock_of(plan.before, plan.kind)
    after_stock, after_unknown = stock_of(actual, plan.kind)
    if before_unknown != after_unknown:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Des cases du joueur ont changé de lisibilité.",
                           Next.REREAD)
    others = {item for item in (*before_stock, *after_stock) if item != plan.product}
    if any(before_stock[item] != after_stock[item] for item in others):
        return EffectCheck(Effect.AMBIGUOUS, "other_state", "Un autre objet du joueur a changé.", Next.SUSPEND)
    if (cell_out is not None and cell_out[0] != plan.product) or (cell_in is not None and not plan.input_before):
        return EffectCheck(Effect.AMBIGUOUS, "other_state", "Four modifié pendant la récupération.", Next.SUSPEND)
    gain = after_stock[plan.product] - before_stock[plan.product]
    out_after = cell_out[1] if cell_out else 0
    cooked_since = (plan.input_before - (cell_in[1] if cell_in else 0)) * plan.result_count
    if gain == 0 and out_after >= plan.quantity:
        return EffectCheck(Effect.ABSENT, "collect_absent", "La sortie est relue intacte : rien n'a été pris.",
                           Next.REREAD)
    if gain >= 1 and gain + out_after == plan.quantity + cooked_since and cooked_since >= 0:
        return EffectCheck(Effect.EXPECTED, "collect_done", f"{gain} x {plan.product} dans l'inventaire : "
                           "conservation exacte.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state",
                       f"Gain {gain}, sortie restante {out_after}, entrée {cell_in}, sortie d'avant {plan.quantity} : "
                       "la conservation ne tient pas.", Next.SUSPEND)


__all__ = ["CollectPlan", "FURNACE_SLOTS", "LATE_GRACE", "NOT_AUTOMATIC", "SMELT_MAX", "SmeltJob", "SmeltPlan",
           "SmeltState", "assess_smelt", "furnace_activity", "furnace_same_state", "job_from_plan", "job_restore",
           "job_snapshot", "plan_collect",
           "plan_smelt", "verify_collect", "verify_furnace_split", "verify_started"]
