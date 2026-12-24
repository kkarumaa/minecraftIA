"""Bateau fabriqué pendant un trajet (BAT-11 ; docs/eau-et-bateaux.md, tâche C6). Simulation seulement.

``BoatBuilder``, porté par ``travel_run.Crossing``, décide s'il vaut la peine de fabriquer un bateau, puis mène le but
``craft`` existant (``BoatCraft``), un pas par tour, avec ses preuves. Aucune entrée propre à ce module.

- Matériaux : seulement ceux que la session a **lus** dans l'inventaire du joueur. Ni récolte, ni coffre.
- Établi : déclaré dans la configuration, atteint à pied par des colonnes connues. Jamais posé.
- Choix : marche vers l'établi, fabrication, puis trajet en bateau depuis l'établi, comparés au trajet sans bateau.
- **Un seul essai par but.** Échec connu : le trajet reprend sans bateau. Effet incertain : le but s'arrête, rien n'est
  renvoyé. Arrêt d'urgence, focus perdu : aucune entrée ensuite, l'établi resté ouvert est signalé.
"""

from .boat import boat_kind
from .boat_chest import item_may_hold
from .crafting_plan import PlanTooLarge
from .goals import CraftGoal, GoalRun, Inventory, _Stop, plan_craft
from .state import Uncertain
from .terrain import EMPTY
from .travel import BOAT, DEFAULT_PACE, MODES, BoatPlan, walk_to

# Bornes, toutes **à qualifier**.
CRAFT_MARGIN = 30.0  # s de but gardées : dessous, la fabrication est abandonnée et l'établi refermé
CRAFT_ACTIONS = 12  # pas que le but doit encore permettre pour commencer
CLOSE_RESERVE = 3  # pas gardés pour refermer l'établi

EMERGENCY = ("stopped", "focus_lost")


class BoatCraft(GoalRun):
    """But ``craft`` mené pendant un trajet. Seule différence : l'heure n'est pas lue par la pause du jeu."""

    def _needs_day_sync(self):
        return False


def boat_items(book):
    """Bateaux et radeaux **sans coffre** que le livre sait fabriquer, triés."""
    return sorted({recipe.result for recipe in book.recipes.values() if recipe.kind in ("shaped", "shapeless")
                   and boat_kind(recipe.result) is not None and not item_may_hold(recipe.result)})


def craftable(book, items, cells, version, table):
    """``(objet, nombre de recettes)`` du bateau que les piles lues ``cells`` suffisent à fabriquer, le moins de
    recettes d'abord, puis l'ordre des noms ; ``None`` sinon. Une case non lue ne compte jamais comme matériau."""
    inventory, found = Inventory("inventory", (), tuple(cells)), []
    for item in items:
        try:
            plan = plan_craft(book, CraftGoal(item, 1, None, table), inventory, None, version)
        except (_Stop, PlanTooLarge, Uncertain):  # manque, choix d'essence, recette inconnue
            continue
        if plan.crafts:
            found.append((len(plan.crafts), item))
    return None if not found else (min(found)[1], min(found)[0])


class BoatBuilder:
    """Fabrication d'un bateau pour le trajet ``trip`` (``Crossing``). ``run`` : but ``craft`` en cours ; ``built`` :
    bateau fabriqué et prouvé, pas encore posé ; ``entry`` : compte rendu."""

    def __init__(self, trip):
        self.trip, self.run, self.built, self.entry = trip, None, None, None
        self.items = None  # bateaux connus du livre de recettes, lus une fois

    # -- choix --

    def consider(self, plan, reading):
        """``plan`` : trajet choisi sans bateau. Vrai si une fabrication vient d'être engagée, parce que l'ensemble est
        estimé strictement plus court."""
        trip = self.trip
        goal, env = trip.run, trip.run.env
        if (self.entry is not None or not getattr(goal, "builds_boat", False) or plan.search or BOAT in plan.modes
                or trip.boat_off or trip.recovering or trip._boat() is not None or trip.wet is not False
                or reading.position is None):
            return False
        if getattr(reading, "phase", None) == "nuit" or getattr(reading, "empty_hands", None) is False:
            return False  # de nuit, seule la direction du lit est permise ; l'établi s'ouvre mains vides
        found = self._possible(env)
        if found is None:
            return False
        best = None
        for table, (item, recipes) in found:
            seconds = self._seconds(env, reading, table, recipes)
            if seconds is not None and (best is None or (seconds, table) < best[:2]):
                best = seconds, table, item
        if (best is None or best[0] >= plan.seconds or goal.time_left() < best[0] + CRAFT_MARGIN
                or goal.max_actions - goal.actions < CRAFT_ACTIONS + CLOSE_RESERVE):
            return False
        self._start(best[1], best[2])
        return True

    def _possible(self, env):
        """``[(établi, (objet, recettes))]``, ou ``None`` : capacités, établi, matériaux lus ou recette manquants."""
        offers = [getattr(env, name, None) for name in ("boat_offered", "craft_offered", "boat_materials")]
        tables = tuple(getattr(env.config, "crafting_tables", ()))
        if not tables or not all(callable(offer) for offer in offers) or not offers[0]() or not offers[1]():
            return None
        if env.boat_carried() is not None:
            return None
        cells = offers[2]()
        if not cells or not any(cells):
            return None
        try:
            book = env.book
        except Uncertain:  # aucune recette lue pour ce client
            return None
        if self.items is None:
            self.items = boat_items(book)
        found = []
        for table in sorted(tuple(table) for table in tables):
            seen = env.terrain.get(table)
            if seen is not None and not seen.contradictions and seen.state == EMPTY:
                continue  # l'établi déclaré n'y est plus
            made = craftable(book, self.items, cells, env.version, table)
            if made is not None:
                found.append((table, made))
        return found or None

    def _seconds(self, env, reading, table, recipes):
        """Durée estimée : aller à l'établi, fabriquer, puis finir le trajet en bateau ; ``None`` sans tel trajet."""
        trip, position = self.trip, tuple(reading.position)
        _block, options = trip.request
        walk = walk_to(env.terrain, env.fluids, position, table, contains=options.get("contains"),
                       steps=options.get("steps", True))
        if walk is None:
            return None
        seconds, feet = walk
        start = (feet[0] + 0.5, float(feet[1]), feet[2] + 0.5) if seconds else position
        try:
            sailing = trip._plan(start, boat=BoatPlan(), modes=(*MODES, BOAT), guess=False, search=False)
        except Uncertain:
            return None
        if BOAT not in sailing.modes:
            return None
        return seconds + DEFAULT_PACE.bench + DEFAULT_PACE.craft * recipes + sailing.seconds

    # -- fabrication --

    def _start(self, table, item):
        goal = self.trip.run
        self.entry = {"item": item, "table": list(table), "status": "started", "reason": None}
        self.run = BoatCraft(CraftGoal(item, 1, None, table), goal.env,
                             max_actions=goal.max_actions - goal.actions - CLOSE_RESERVE, max_seconds=goal.max_seconds)
        self.run.trip.walk_only = True  # l'établi se rejoint à pied : ni nage, ni bateau, ni passage sur la lave
        self.run.trip.escapes = self.trip.escapes

    def step(self):
        """Un pas du but ``craft``. À la fin, le trajet reprend, avec le bateau ou sans lui."""
        run = self.run
        if self.trip.run.time_left() < CRAFT_MARGIN and run.ending is None:
            report = self._advance(lambda: run.abort("budget", close_menu=True))
        else:
            report = self._advance(run.step)
        if report is not None:
            self._end(report)

    def _advance(self, act):
        """Mène ``act`` et reporte dans le but du trajet les pas et les lectures qu'il a coûtés."""
        goal, run = self.trip.run, self.run
        actions, reads, steps = run.actions, run.reads, len(run.steps)
        base = goal.actions - actions
        try:
            return act()
        finally:
            goal.actions += run.actions - actions
            goal.reads += run.reads - reads
            goal.steps.extend({**step, "n": step.get("n", 0) + base} for step in run.steps[steps:])

    def _adopt(self, status, reason):
        """Le but ``craft`` est fini : le trajet reprend ce qu'il sait du joueur."""
        trip, inner = self.trip, self.run.trip
        trip.wet, trip.landed_at, trip.last = inner.wet, inner.landed_at, inner.last or trip.last
        trip.escapes, trip.pending, trip.settled = inner.escapes, inner.pending, False
        for mode in inner.modes:
            trip.note(mode)
        self.entry.update(status=status, reason=reason)
        self.run = None

    def _end(self, report):
        evidence, inner, trip = report.evidence, self.run.trip, self.trip
        closing = evidence.get("close_on_cancel") or {}  # fermeture de l'établi, coupée à son tour
        closed = (closing.get("code") or "stopped") if closing.get("status") == "interrupted" else None
        codes = inner.cut, report.reason, evidence.get("code"), closed
        cut = next((code for code in codes if code in EMERGENCY), None)
        done = report.status == "succeeded"
        self._adopt("built" if done else "uncertain" if report.status == "uncertain" else "failed",
                    None if done else report.reason)
        if cut is not None or report.status == "uncertain":  # aucune entrée ensuite
            trip.cut = cut or False
            self._left_open(cut or "effect_unverified")
            raise _Stop(report.status, report.reason if cut is None or report.status == "uncertain" else cut,
                        step=evidence.get("step", "craft"), code=cut or evidence.get("code"),
                        engine_reason=evidence.get("engine_reason"), boat_built=dict(self.entry))
        if done:
            self.built = self.entry["item"]
        self._back()

    def _back(self):
        """Retour prouvé à la vue de jeu avant tout autre pas ; dans l'eau, aucun menu n'est ouvert."""
        if self.trip.wet is False:
            self.trip._leave_menu("crafting")

    def _left_open(self, reason):
        """Établi que le moteur tient encore pour ouvert, sans aucune lecture."""
        if getattr(self.trip.run.env, "opened", None) is not None:
            self.trip.menu_left_open = {"menu": "crafting", "reason": reason}

    def abort(self, reason, close_menu):
        """Abandonne la fabrication en cours. ``close_menu`` : l'établi ouvert est refermé par le but ``craft`` ; sinon
        aucune entrée, et il est signalé."""
        if self.run is None:
            return
        report = self._advance(lambda: self.run.abort(reason, close_menu=close_menu))
        self._adopt("abandoned", reason)
        left = report.evidence.get("menu_left_open")
        if left is not None:
            self.trip.menu_left_open = dict(left)
        elif not close_menu or report.status == "uncertain":  # rien envoyé, ou fermeture non prouvée
            self._left_open(reason)


__all__ = ["BoatBuilder", "BoatCraft", "boat_items", "craftable"]
