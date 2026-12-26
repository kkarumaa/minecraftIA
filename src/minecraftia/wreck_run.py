"""But ``loot_wreck`` (SUB-05, docs/eau-et-bateaux.md, tâche D4) : chercher une épave ou une ruine sous-marine, prendre
un objet dans ses coffres autorisés et ressortir. Essayé en jeu sur des décors bâtis (10.158).

``{"kind": "loot_wreck", "item", "quantity", "structure"?, "radius"?, "seconds"?}``. **Hors du catalogue** : ``goals``
ne l'accepte que de ``run_goal`` ; ``parse_goal``, donc ``delegate``, le refuse tant que l'opérateur n'a pas accepté ce
format.

Déroulement : recherche de ``FindRun`` (balayages, pas bornés, trajets communs) jusqu'à une structure reconnue et un
coffre **lu** ; coffre non déclaré : place et motif rendus, sans y entrer. Puis, par coffre, le premier accès admis :

1. ``ashore`` : tête à l'air, par la marche et les traversées ordinaires ;
2. ``pocket`` : ``swim_to_pocket`` (D3), sortie sur une berge de la poche, coffre, retour par le même passage ;
3. ``breath`` : ``read_effects``, ``drink_potion`` au besoin (D1), puis ``loot_submerged`` (D7) d'une seule traite.

Tout échec connu ferme le menu, ramène le joueur, puis rend son motif. Un clic sans preuve n'est jamais renvoyé : le
gain se prouve à la fin, par l'inventaire relu. Arrêt d'urgence ou focus perdu : aucune entrée ne suit.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from .breath_trip import MAX_WATER_LOOKS, landing_doubt, sights, surface_sight
from .cave import under
from .effects import WATER_BREATHING
from .engine import WALK_ZONE_MARGIN, Stopped, block_center
from .explore import DEFAULT_FIND_RADIUS, FindGoal, ResourceSpec, column_of, max_scans, parse_find_goal
from .goals import (
    ANNOUNCE_OVERHEAD,
    MAX_QUANTITY,
    NO_CLOSE_REASONS,
    FindRun,
    GoalReport,
    GoalRun,
    _item,
    _items,
    _Stop,
)
from .interactions import near
from .potions import sky_cell
from .state import Uncertain
from .travel_run import EMERGENCY, SAFETY_REASONS, Crossing, OnFire
from .water_map import DRY
from .wreck import (
    ANY,
    ASHORE,
    BREATH,
    CHEST,
    CHEST_SECONDS,
    MARKER_IDS,
    POCKET,
    STRUCTURES,
    ashore,
    breath_ways,
    chest_refusal,
    chests_in,
    choose,
    closer_looks,
    from_a_pocket,
    in_reach_of,
    part_of,
    pocket_ways,
    recognise,
    same_sheet,
    water_doubts,
)

KIND = "loot_wreck"
GOAL_KEYS = {"kind", "item", "quantity", "structure", "radius", "seconds"}
DEFAULT_SECONDS = 300
POTION = "minecraft:potion"
# Bornes d'un but, toutes **à qualifier**.
MAX_WRECK_ACTIONS = 160
MAX_CHESTS = 4
MAX_WALKS = 40  # pas vers une surface de départ, tous coffres confondus
MAX_STATION = 30  # tours pour atteindre, viser et ouvrir un coffre tête à l'air
INSIDE_STATION = 6  # les mêmes, dans une poche : le coffre s'ouvre de la berge ou pas du tout
RETURN_TRIES = 2  # passages de retour demandés depuis une poche
HAND_TRIES = 3  # choix d'une case vide de la barre rapide
DRY_LOOKS = 2  # regards pour prouver que la tête est à l'air avant d'ouvrir
MAX_CLOSER = 10  # regards rapprochés (``wreck.closer_looks``) par but
CLOSER_SECONDS = 15.0  # s de but gardées pour l'un d'eux
POCKET_SECONDS = 120.0  # s de but gardées pour une poche : aller, coffre, retour
TRIP_MARGIN = 60.0  # s de but gardées en plus d'un trajet immergé
BANK_SECONDS = 60  # s accordées à la sortie sur la berge d'une poche
MAX_DRINK = 470  # s : borne de ``drink_potion``
# Issues d'un coffre après lesquelles un autre peut encore compléter la quantité.
NEXT = frozenset({"item_absent", "quantity_not_reached", "transfers_bounded", "chest_unreachable",
                  "submerged_needs_breathing"})


@dataclass(frozen=True)
class WreckGoal(FindGoal):
    """But ``loot_wreck`` : les champs d'une recherche (``FindGoal``), l'objet, sa quantité et la structure voulue."""

    item: str = ""
    quantity: int = 1
    structure: str = ANY


def parse_wreck_goal(goal, config):
    """``WreckGoal`` ; ``Uncertain`` (motif lisible) sinon. Rayon et durée : règles de ``find``. Aucune lecture."""
    if not isinstance(goal, dict) or goal.get("kind") != KIND:
        raise Uncertain(f"But : « kind » vaut {KIND}.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    item, quantity, structure = _item(goal.get("item"), "item"), goal.get("quantity"), goal.get("structure", ANY)
    if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        raise Uncertain(f"quantity : entier de 1 à {MAX_QUANTITY} attendu.")
    if structure not in STRUCTURES:
        raise Uncertain("structure : " + ", ".join(STRUCTURES) + " attendu.")
    if not getattr(config, "chests", ()):
        raise Uncertain("no_chest_authorized : la configuration ne déclare aucun coffre, aucun ne pourrait s'ouvrir.")
    found = parse_find_goal({"kind": "find", "resource": "stone", "radius": goal.get("radius", DEFAULT_FIND_RADIUS),
                             "seconds": goal.get("seconds", DEFAULT_SECONDS)}, config)
    spec = ResourceSpec(structure, "named", (), MARKER_IDS, frozenset(), "all")
    return WreckGoal(spec, found.radius, found.seconds, goal.get("radius"), item, quantity, structure)


def announce_wreck(goal):
    """Délai annoncé, sans lecture du jeu ; même forme que ``goals.announce_goal``. ``chest_seconds`` : durée maximale
    d'un coffre ouvert sous l'eau."""
    deadline = round(ANNOUNCE_OVERHEAD + goal.seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_WRECK_ACTIONS + max_scans(goal), "cook_seconds": 0.0,
            "chest_seconds": CHEST_SECONDS}


class _Trip(Crossing):
    """Trajets communs. ``held`` : le joueur est dans l'eau parce que le but l'y mène ; ``step`` ne le conduit alors
    pas à la berge. La mise au sec d'un but qui s'arrête (``save``) n'en dépend pas."""

    held = False

    def step(self):
        return False if self.held else super().step()


class WreckRun(FindRun):
    """Machine à états d'un but ``loot_wreck``. Après ``scan`` et ``explore`` : ``choose``, puis les phases d'un accès,
    ``settle`` (joueur au sec, coffre suivant ou fin) et ``prove`` (inventaire relu)."""

    def __init__(self, goal, env, *, max_actions=MAX_WRECK_ACTIONS, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.trip = _Trip(self)
        self.structure, self.chests, self.refused = None, (), []
        self.done = []  # coffres quittés, avec leur issue
        self.failed_ways, self.failed_banks = set(), set()  # ``(coffre, accès)`` écartés ; berges hors d'atteinte
        self.no_breath = False  # aucun effet assez long, ni potion : plus aucun trajet immergé pour ce but
        self.chest = self.access = None
        self.inside = False  # posé dans une poche : le retour reste dû
        self.menu = "closed"  # ``maybe_open`` dès l'appui
        self.problem, self.detail = None, None  # échec connu du coffre en cours
        self.taken, self.click, self.stock = 0, None, None
        self.before = self.gain = None  # lecture de l'inventaire avant de partir ; gain prouvé
        self.walks = self.tries = self.returns = self.ground_looks = self.water_looks = 0
        self.aimed = set()  # cases d'eau déjà visées de la terre ferme (D10)
        self.closer, self.closely = 0, set()  # regards rapprochés sur une structure entrevue ; cases déjà visées
        self.landings = set()  # doutes déjà regardés sur la surface où l'élan de l'entrée peut porter le joueur

    # -- recherche -------------------------------------------------------------------------------------------

    def _declared(self):
        return {tuple(chest) for chest in getattr(self.env.config, "chests", ())}

    def _start(self):
        super()._start()  # l'offre se juge sur la lecture qu'il fait
        if not self.trip.offered():
            raise _Stop("blocked", "water_unavailable",
                        detail="Ce backend ne lit pas les fluides ou n'offre pas la nage : rien ne peut être jugé.")

    def _check_found(self, position):
        """Remplace celle de ``find`` : une structure reconnue, puis un coffre lu en elle. Un coffre déclaré ouvre la
        suite ; un coffre non déclaré n'arrête la recherche que si aucun déclaré ne peut plus s'y trouver."""
        env, goal, declared = self.env, self.goal, self._declared()
        found = recognise(env.terrain, env.fluids, self.fresh, goal.structure, center=self.center, radius=goal.radius,
                          zone=self._zone())
        self.structure, self.refused, unread = found[0] if found else None, [], False
        for structure in found:  # toutes jugées avant de conclure : un coffre refusé n'en cache pas un autre
            # Un coffre déclaré déjà lu dans la session compte aussi : celui d'une poche ne se voit d'aucune berge. Il
            # est de toute façon visé et relu avant d'être ouvert.
            seen = chests_in(env.terrain, self.fresh | declared, structure)
            codes = {chest: chest_refusal(env.terrain, chest, declared) for chest in seen}
            self.refused += [{"at": list(chest), "reason": code} for chest, code in codes.items() if code is not None]
            unread = unread or any(in_reach_of(structure, chest) and chest not in seen for chest in declared)
            self.chests = tuple(chest for chest in seen if codes[chest] is None)[:MAX_CHESTS]
            if self.chests:
                self.structure, self.target, self.phase = structure, None, "choose"
                raise _Found
        if self.refused and not unread:
            raise _Stop("blocked", self.refused[0]["reason"],
                        detail="Coffre trouvé, non autorisé par la configuration : la structure n'est pas visitée.")

    def _scan(self):
        try:
            super()._scan()
        except _Found:
            return
        self.phase = "closer"

    def _closer(self):
        """Une structure à peine entrevue se regarde de plus près avant d'explorer ailleurs, tant que chaque tour en
        apprend quelque chose."""
        env, position = self.env, self._game_position()
        cells = () if self.closer >= MAX_CLOSER or self._left() < CLOSER_SECONDS else closer_looks(
            env.terrain, env.fluids, self.fresh, position, self._declared(), self.closely)
        self.phase = "explore"
        if not cells:
            return
        self.closer += 1
        self.closely.update(cells)
        before, snapshot = self._marks(), self._snapshot()
        try:
            self._try("scan_area", {"targets": [list(cell) for cell in cells], "water": True})
        finally:
            self._absorb(snapshot)
        try:
            self._check_found(position)
        except _Found:
            return
        if self._marks() > before:
            self.phase = "closer"

    def _marks(self):
        """Combien de coffres et de blocs d'une structure la recherche a lus."""
        blocks = [cell.block for cell in map(self.env.terrain.get, self.fresh) if cell is not None]
        return sum(block == CHEST or part_of(block) is not None for block in blocks)

    def _explore(self):
        try:
            super()._explore()
        except _Found:
            pass

    def _not_found(self, stop, **detail):
        if self.chests:
            raise _Stop("blocked", self.problem or "budget_exhausted", stop=stop, **detail)
        reason = self.refused[0]["reason"] if self.refused else "not_found" if self.structure is None else \
            "no_chest_seen"
        raise _Stop("blocked", reason, not_found={"stop": stop, **detail})

    # -- garde-fous communs ----------------------------------------------------------------------------------

    def _budget(self):
        """Dans une poche ou sous l'eau, chaque phase est bornée et mène au retour : un budget épuisé n'y change rien
        avant la berge."""
        if not (self.inside or self.trip.held):
            super()._budget()

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Ce but ouvre des menus : fermeture commune de ``GoalRun``, puis ce qui en est su."""
        if self.menu == "closed":
            return stop
        found = GoalRun._close_on_block(self, stop, key=key, cancelled=cancelled)
        entry = found.evidence.get(key)
        if entry is None and found.status == "blocked" and found.reason not in NO_CLOSE_REASONS \
                and found.evidence.get("step") != "close" or (entry or {}).get("status") == "closed":
            self.menu = "closed"
        return found

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return GoalRun.abort(self, reason, status, close_menu=close_menu, **evidence)

    def _evidence(self):
        trip = self.trip
        evidence = {**super()._evidence(), "item": self.goal.item, "quantity": self.goal.quantity,
                    "structure": None if self.structure is None else self.structure.public(),
                    "chests": [dict(entry) for entry in self.done], "chests_refused": list(self.refused),
                    "gain": self.gain, "menu": self.menu, "in_water": trip.wet}
        if self.chest is not None:  # but arrêté avant la fin de ce coffre : ce qui en est su
            evidence["chest_in_progress"] = {"at": list(self.chest), "count": self.taken, "stock": self.stock,
                                             "click": self.click, "reason": self.problem}
        if trip.cut and trip.wet is False:
            evidence["in_water"] = None  # rien n'est relu après un arrêt
        if self.menu != "closed":
            evidence["menu_left_open"] = {"menu": "chest", "proven": self.menu == "open"}
        if self.inside:
            evidence["sheltered"] = {"at": list(self.access.stand), "return_by": list(self.access.home)}
        return evidence

    def act(self, name, args):
        """Un pas commun. ``open`` n'est demandé que tête à un air prouvé ; ``menu`` suit chaque geste."""
        if name == "open":
            self._head_in_air()
            self.menu = "maybe_open"
        try:
            outcome = super().act(name, args)
        except OnFire:
            self.menu = "closed" if name == "open" else self.menu
            raise
        except _Stop as stop:
            if name == "open" and stop.status == "blocked":  # refusé avant tout appui, ou jamais parti
                self.menu = "closed"
            raise
        self.menu = {"open": "open", "close": "closed"}.get(name, self.menu)
        return outcome

    def _head_in_air(self):
        """Terre ferme prouvée et case de la tête prouvée sans fluide ; sinon aucun coffre ne s'ouvre d'ici."""
        reading = self.read(self.env.observe).reading
        if reading.position is not None and self.trip.locate(reading) is False and self._dry_head(reading.position):
            return
        raise _Stop("blocked", "air_unproven", detail="La tête n'est pas prouvée à l'air : aucun coffre ouvert d'ici.")

    def _dry_head(self, position):
        head = math.floor(position[0]), math.floor(position[1] + 0.05) + 1, math.floor(position[2])
        return self.env.fluids.state(head) == DRY

    @staticmethod
    def _final(stop):
        """Arrêt qu'aucun autre accès ne doit suivre : interruption, effet incertain, garde-fou de survie."""
        return (stop.status != "blocked" or stop.reason in EMERGENCY or stop.evidence.get("code") in EMERGENCY
                or "vitals" in stop.evidence)

    # -- choix de l'accès ------------------------------------------------------------------------------------

    def _allowed(self, cell):
        zone = self._zone()
        return zone is None or zone.contains(block_center(cell), WALK_ZONE_MARGIN)

    def _offers(self, *names):
        offered = getattr(self.env, "rapids_offered", None)
        return callable(offered) and all(offered(name) for name in names)

    def _ways(self):
        """Accès possibles d'après les cartes, dans l'ordre : air d'abord, respiration aquatique ensuite."""
        env, chest = self.env, self.chest
        found = ashore(env.terrain, env.fluids, chest)
        ways = [] if found is None else [found]
        if self._offers("swim_to_pocket"):
            pockets = pocket_ways(env.terrain, env.fluids, chest, env.dive_seconds(), allowed=self._allowed)
            # Une place qui est la berge même d'une poche ne se rejoint sans doute pas à pied : la poche d'abord.
            ways = [*pockets, *ways] if found is not None and any(way.stand == found.stand for way in pockets) \
                else [*ways, *pockets]
        if self._offers("loot_submerged", "read_effects") and not self.no_breath:
            ways += breath_ways(env.terrain, env.fluids, chest, allowed=self._allowed)
        return [way for way in ways if (chest, way) not in self.failed_ways and way.bank not in self.failed_banks]

    def _choose(self):
        position = self._game_position()
        if self.chest is None:
            left = [chest for chest in self.chests if list(chest) not in [entry["at"] for entry in self.done]]
            if not left:
                self.phase = "prove"
                return
            self.chest = min(left, key=lambda chest: (math.dist(position, block_center(chest)), chest))
            self.problem = self.detail = None
        if self.before is None:
            self.phase = "count"
            return
        ways = self._ways()
        if ways and ways[0].mode == ASHORE and self.problem is None and self._offers("swim_to_pocket") \
                and from_a_pocket(self.env.terrain, self.env.fluids, ways[0], self.chest) and self._look_at_water():
            return  # avant de chercher un chemin à pied : l'eau qui mènerait à cette berge
        if not ways:
            if self.problem is None and self._look_at_water():
                return
            # Sans accès à l'air et sans effet prouvé, un coffre immergé est refusé avant d'entrer dans l'eau.
            self._leave_chest(self.problem or "chest_unreachable")
            return
        self.access, self.problem, self.detail = ways[0], None, None
        self.tries = self.returns = self.ground_looks = 0
        self.phase = "station" if self.access.mode == ASHORE else "walk"

    def _look_at_water(self):
        """Aucun accès connu : regarder l'eau d'un trajet jusqu'au coffre, joueur prouvé au sec, ``MAX_WATER_LOOKS``
        fois au plus par but et jamais deux fois la même case (D10). Faux si aucun regard n'y peut plus rien."""
        env, breath = self.env, self._offers("loot_submerged", "read_effects") and not self.no_breath
        pocket = self._offers("swim_to_pocket")
        if self.water_looks >= MAX_WATER_LOOKS or not (breath or pocket) or not self._scan_offered():
            return False
        reading = self.read(env.observe).reading
        if reading.position is None or self.trip.wet is not False:
            return False
        cells = sights(reading.position, water_doubts(env.terrain, env.fluids, self.chest, self.aimed, breath=breath,
                                                      pocket=pocket, allowed=self._allowed))
        if not cells:
            return False
        if self.trip.locate(reading) is not False or self._ground_unnamed(reading.position):
            try:
                return self._prove_dry(reading, named=True)
            except _Stop as stop:
                if self._final(stop):
                    raise
                return False
        self.water_looks += 1
        self.aimed.update(cells)
        self._try("scan_area", {"targets": [list(cell) for cell in cells], "water": True})
        return True

    def _look_at_landing(self):
        """Sur la berge de départ : regarder la surface où l'élan de l'entrée peut porter le joueur (D10), dans la même
        borne que les autres regards. Restée inconnue, rien n'est supposé : le trajet la jugera après l'entrée."""
        env, access = self.env, self.access
        doubt = landing_doubt(env.terrain, env.fluids, access.bank, access.home)
        if (doubt is None or doubt in self.landings or self.water_looks >= MAX_WATER_LOOKS
                or not self._scan_offered()):
            return False
        self.landings.add(doubt)
        self.water_looks += 1
        sight = surface_sight(self._game_position(), doubt, access.home[1])
        self._try("scan_area", {"targets": [list(sight)], "water": True})
        return True

    def _count(self):
        """Inventaire lu avant de partir : référence du gain. Le menu du joueur s'ouvre et se referme."""
        self.before = self._pack()
        self.phase = "choose"

    def _pack(self):
        self.actions += 1
        self.steps.append({"n": self.actions, "name": "read_player", "source": "full"})
        return self.read(lambda: self.env.read_player("full"))

    def _drop_way(self, reason, detail=None):
        """Cet accès ne convient pas ; joueur au sec. Le suivant est essayé, sinon le coffre est laissé."""
        self.failed_ways.add((self.chest, self.access))
        self.problem, self.detail = reason, detail
        self.phase = "choose"

    def _leave_chest(self, reason):
        """Issue du coffre en cours, puis la suite."""
        mode = None if self.access is None else self.access.mode
        self.done.append({"at": list(self.chest), "status": "emptied" if reason is None else "left", "reason": reason,
                          "access": mode, "count": self.taken, "stock": self.stock, "click": self.click,
                          **({"detail": self.detail} if self.detail else {})})
        self.chest, self.access, self.stock, self.taken = None, None, None, 0
        total = sum(entry["count"] for entry in self.done)
        last = total >= self.goal.quantity or reason is not None and reason not in NEXT or self.click is not None
        self.problem, self.phase = reason, "prove" if last else "choose"

    def _hands(self):
        """Mains vides, exigées par tout coffre. Vrai si la case choisie vient de changer."""
        if getattr(self.read(self.env.observe).reading, "empty_hands", None) is True:
            return False
        slot = getattr(self.env, "empty_slot", lambda: None)()
        if slot is None:
            raise _Stop("blocked", "hands_not_empty", detail="Aucune case vide lue dans la barre rapide : les mains ne "
                                                             "peuvent pas être vidées.")
        self.act("select_hotbar", {"slot": slot})
        return True

    # -- coffre ouvert tête à l'air ------------------------------------------------------------------------

    def _station(self):
        """Atteindre, viser, ouvrir (``GoalRun.station``). Dans une poche : de la berge seulement, sans autre trajet."""
        self.tries += 1
        try:
            if self.menu == "closed":
                reading = self.read(self.env.observe).reading
                if self.inside and (reading.position is None or not near(reading, self.chest)):
                    raise _Stop("blocked", "chest_unreachable", detail="Coffre hors de portée de la berge.")
                if self.tries > (INSIDE_STATION if self.inside else MAX_STATION):
                    raise _Stop("blocked", "chest_unreachable", detail="Trop d'essais pour viser le coffre.")
                if reading.position is not None and near(reading, self.chest) and (
                        self._prove_dry(reading) or self._hands()):
                    return
            if self.station(self.chest, "chest"):
                self.phase = "loot"
        except _Stop as stop:
            self._chest_stop(stop)

    def _ground_unnamed(self, position):
        """Le sol sous le joueur porte, mais son bloc n'a pas été lu : la berge où il se tient ne serait pas admise."""
        ground = self.env.terrain.get((math.floor(position[0]), round(position[1]) - 1, math.floor(position[2])))
        return self.ground_looks < DRY_LOOKS and (ground is None or ground.block is None)

    def _prove_dry(self, reading, named=False):
        """Sol sous le joueur, ou case de sa tête, pas encore prouvés secs : un regard vers le sol, qui traverse aussi
        la tête et les pieds. Un sol déjà connu ne dit rien de la tête : aucun coffre ne s'ouvrirait."""
        wet = self.trip.locate(reading)
        done = wet is False and self._dry_head(reading.position)
        if self.ground_looks >= DRY_LOOKS or wet or done and not (named and self._ground_unnamed(reading.position)):
            return False
        self.ground_looks += 1
        x, y, z = reading.position
        self.act("scan_area", {"targets": [[math.floor(x), round(y) - 1, math.floor(z)]], "water": True})
        return True

    def _chest_stop(self, stop):
        """Échec connu près du coffre : menu fermé, puis retour, ou accès suivant. Le reste arrête le but."""
        reason = stop.reason
        if (stop.status == "uncertain" and stop.evidence.get("step") == "open" and self.trip.wet is False
                and stop.evidence.get("code") not in EMERGENCY and self._settled()):
            # Appui sans preuve : relu, jamais renvoyé. Un menu montré par une lecture est refermé.
            seen = self.read(self.env.observe).reading.screen
            self.menu, reason = "closed" if seen == "jeu" else "open", "open_unproven"
        elif self._final(stop) or self.trip.wet is not False:
            raise stop
        self.detail = str(stop.evidence.get("engine_reason") or stop.evidence.get("detail") or stop.reason)
        if self.menu != "closed":
            self.problem, self.phase = reason, "shut"
        elif self.inside:
            self.problem, self.phase = reason, "back"
        else:
            self._drop_way("chest_unreachable" if reason in ("not_in_position", "path_blocked") else reason,
                           self.detail)

    def _loot(self):
        """Une lecture, puis au plus une pile entière. Le coffre est quitté dès que la suite n'est pas sûre."""
        inventory = self.read(self.env.inventory)
        stacks, item = inventory.stacks("container", self.goal.item), self.goal.item
        self.stock = sum(stacks) if self.stock is None else self.stock
        left = self.goal.quantity - sum(entry["count"] for entry in self.done) - self.taken
        self.phase = "shut"
        if left <= 0:
            return
        if not stacks:
            self.problem = "content_unreadable" if inventory.unknown("container") else \
                "quantity_not_reached" if self.taken else "item_absent"
            return
        if not inventory.free_slots("player") and not inventory.stacks("player", item):
            self.problem = "inventory_full"
            return
        count = choose(stacks, left)[0]
        try:
            self.act("transfer_exact", {"direction": "take", "item": item, "quantity": count})
        except _Stop as stop:
            if stop.status == "uncertain" and stop.evidence.get("code") not in EMERGENCY and self._settled():
                self.click = "settled"  # relu sans entrée ; jamais renvoyé, l'inventaire dira le gain
                self.problem = "click_unproven"
                return
            if self._final(stop):
                raise
            self.detail = str(stop.evidence.get("engine_reason") or stop.reason)
            self.problem = "inventory_full" if "destination_full" in self.detail else stop.reason
            return
        self.taken += count
        self.phase = "loot"

    def _settled(self):
        """Clic sans preuve : une relecture sans aucune entrée. Vrai si plus rien n'est en attente : le menu peut alors
        être fermé."""
        reconcile = getattr(self.env, "reconcile", None)
        outcome = reconcile() if callable(reconcile) else None
        status = "uncertain" if outcome is None else outcome.status
        self.steps.append({"n": self.actions, "name": "reconcile", "status": status})
        return status != "uncertain"

    def _shut(self):
        self.act("close", {})
        if self.inside:
            self.phase = "back"
        else:
            self._leave_chest(self.problem)

    # -- vers la surface de départ -----------------------------------------------------------------------

    def _walk(self):
        """Un pas vers la berge ``bank`` de la surface de départ, par le calcul de trajet commun."""
        bank, position = self.access.bank, self._game_position()

        def there(point):
            return column_of(point) == (bank[0], bank[2]) and abs(point[1] - bank[1]) <= 0.05
        if there(position):
            self.phase = "ready"
            return
        self.walks += 1
        if self.walks > MAX_WALKS or self.time_left() <= 0:
            raise _Stop("blocked", "budget_exhausted", detail="Plus de pas ou de temps pour rejoindre l'eau.")
        zone = self._zone()
        contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
        try:
            move = self.trip.next(position, bank, reach=0.0, steps=self._offered("step_offered"), arrive=there,
                                  contains=contains)
        except Uncertain as error:
            if isinstance(error, Stopped) or getattr(error, "code", "") in EMERGENCY:
                raise
            self.failed_banks.add(bank)
            self._drop_way("chest_unreachable", str(error))
            return
        if move is None:
            return
        try:
            self.act(move[0], {"to": move[1]})
        except _Stop as stop:
            if self._final(stop):
                raise
            self.failed_banks.add(bank)
            self._drop_way("chest_unreachable", str(stop.evidence.get("engine_reason") or stop.reason))

    def _ready(self):
        """Sur la berge : temps et effet jugés **avant** d'entrer dans l'eau."""
        access = self.access
        needed = POCKET_SECONDS if access.mode == POCKET else access.need + TRIP_MARGIN
        if self.time_left() < needed:
            raise _Stop("blocked", "budget_exhausted", needed_seconds=round(needed, 1))
        if self._look_at_landing():
            return
        if access.mode == POCKET:
            self.phase = "enter"
            return
        self._try("read_effects", {})
        self.phase = "drink" if self._breathing() < access.need else "bare"

    def _breathing(self):
        left = getattr(self.env, "breathing_left", lambda: None)()
        return 0.0 if left is None else left

    def _try(self, name, args):
        """Un geste dont le refus connu ne change que la suite : vrai s'il a réussi."""
        try:
            self.act(name, args)
        except _Stop as stop:
            if self._final(stop):
                raise
            self.detail = str(stop.evidence.get("engine_reason") or stop.reason)
            return False
        return True

    def _drink(self):
        """Une potion au plus : tenir, boire, relire l'effet. Sans effet assez long, refus **avant** l'entrée."""
        seconds = math.ceil(self.access.need)
        if (seconds <= MAX_DRINK and self._offers("drink_potion") and self._try("hold_item", {"item": POTION})
                and self._look_up() and self._try("drink_potion", {"effect": WATER_BREATHING, "seconds": seconds})
                and self._breathing() >= self.access.need):
            self.phase = "bare"
            return
        self.no_breath = True  # le trajet le plus court d'abord : les autres demandent plus encore
        self._drop_way("submerged_needs_breathing", self.detail)

    def _look_up(self):
        """Regard vers le ciel avant de boire. Refusé, il ne change rien : ``drink_potion`` juge seul la visée."""
        position = self.read(self.env.observe).reading.position
        if position is not None:
            self._try("scan_area", {"targets": [sky_cell(position)], "water": True})
        return True

    def _bare(self):
        """Mains vides avant l'eau : la potion bue laisse une fiole."""
        self.tries += 1
        if not self._hands():
            self.phase = "enter"
        elif self.tries > HAND_TRIES:
            raise _Stop("blocked", "hands_not_empty", detail="Mains encore occupées après le choix d'une case vide.")

    # -- dans l'eau ------------------------------------------------------------------------------------------

    def _swim(self, name, args):
        """Un pas de nage du but : ``(réussi, compte rendu)``. Effet incertain ou interruption : le but s'arrête, et la
        mise au sec commune prend la suite si elle est permise."""
        trip = self.trip
        try:
            outcome, swim = trip._propose(name, args)
        except OnFire:  # la réaction au feu déplace le joueur : ce coffre est abandonné ensuite
            trip.held, self.phase = False, "give_up"
            raise
        except _Stop:
            trip.held = False
            raise
        if outcome.status == "uncertain" or trip.cut:
            trip.held = False
            trip._raise(name, outcome, swim, SAFETY_REASONS.get(swim.get("reason"), "drift"))
        if outcome.status != "confirmed":
            self.detail = f"{swim.get('reason') or outcome.reason}"
        return outcome.status == "confirmed", swim

    def _give_up(self):
        raise _Stop("blocked", "hazard", detail="Le joueur a touché la lave ou le feu pendant l'accès au coffre.")

    def _enter(self):
        home = self.access.home
        self.trip.request = None  # au retour, la berge connue la plus proche : celle d'où il part
        self.trip.entered += 1
        entered, swim = self._swim("enter_water", {"to": [home[0], home[2]]})
        self.trip.held = entered
        if entered:
            to = self.access.stand if self.access.mode == BREATH else under(self.access.pocket)
            try:
                self.trip.recentre(home, to)
            except OnFire:
                self.trip.held, self.phase = False, "give_up"
                raise
            except _Stop:
                self.trip.held = False
                raise
            self.phase = "dive" if self.access.mode == BREATH else "pocket"
        elif self.trip.wet is False:
            self._drop_way("chest_unreachable", self.detail)
        else:
            self.problem, self.phase = swim.get("reason") or "entry_failed", "settle"

    def _dive(self):
        """Trajet immergé, coffre compris (D7) : le retour y est mené quoi qu'il arrive."""
        access, left = self.access, self.goal.quantity - sum(entry["count"] for entry in self.done)
        try:
            done, swim = self._swim("loot_submerged", {"to": list(access.stand), "chest": list(self.chest),
                                                       "item": self.goal.item, "quantity": left})
        finally:
            self._chest_seen((self.trip.last or {}).get("chest"))
        self.trip.held = False
        if not done:
            self.problem = swim.get("reason") or "engine_refused"
        self.phase = "settle"
        if self.menu != "closed":  # revenu sans preuve de la fermeture : relire, refermer au besoin
            self.trip._leave_menu("chest")
            self.menu = "closed"

    def _chest_seen(self, chest):
        if isinstance(chest, dict):
            self.taken, self.stock, self.menu = chest.get("count", 0), chest.get("stock"), chest.get("menu", "closed")
            self.click = chest.get("click") or self.click
            self.detail = chest.get("detail") or self.detail

    def _pocket(self):
        """Vers la poche (D3). Manquée, le joueur est revenu à son dernier air prouvé."""
        done, swim = self._swim("swim_to_pocket", {"to": list(self.access.pocket)})
        if done:
            self.phase = "land"
            return
        self.problem = swim.get("reason") or "engine_refused"
        self._homeward(swim)

    def _homeward(self, swim):
        """À la surface de départ, la suite est la berge ; ailleurs, le passage de retour reste dû."""
        away = swim.get("air") is not None and not self._at_home(swim)
        self.phase = "home" if away else "settle"
        self.trip.held = away

    def _at_home(self, swim):
        """Dernier air prouvé sur la nappe de départ : la berge se rejoint en nageant, sans autre passage."""
        air = swim.get("air")
        return air is not None and same_sheet(self.env.terrain, self.env.fluids, tuple(air), self.access.home)

    def _land(self):
        """Sortie sur la berge de la poche, d'où le coffre se voit."""
        stand = self.access.stand
        landed, swim = self._swim("leave_water", {"seconds": BANK_SECONDS, "to": [stand[0], stand[2]]})
        if landed and self.trip.wet is False:
            self.inside, self.tries, self.phase = True, 0, "station"
            return
        self.problem, self.phase = swim.get("reason") or "exit_failed", "home"

    def _back(self):
        """De la berge à l'eau de la poche."""
        pocket = self.access.pocket
        entered, _ = self._swim("enter_water", {"to": [pocket[0], pocket[2]]})
        self.returns += 1
        if entered:
            self.inside, self.trip.held, self.phase = False, True, "home"
        elif self.returns >= RETURN_TRIES or self.trip.wet is not False:
            raise _Stop("blocked", "return_blocked", cause=self.problem, detail=self.detail)

    def _home(self):
        """Passage de retour. Refusé ou manqué à chaque essai : le joueur reste à l'air de la poche, au sec."""
        self.returns += 1
        done, swim = self._swim("swim_to_pocket", {"to": list(self.access.exit or self.access.home)})
        if done or self._at_home(swim):
            self.trip.held, self.phase = False, "settle"
        elif self.returns > RETURN_TRIES:
            self.trip.held = False
            raise _Stop("blocked", "return_blocked", cause=self.problem, detail=self.detail,
                        return_by=list(self.access.home))

    # -- fin -------------------------------------------------------------------------------------------------

    def _settle(self):
        """Atteinte seulement au sec : ``Crossing.step`` a mené le joueur à la berge."""
        self._leave_chest(self.problem)

    def _prove(self):
        """Gain prouvé par l'inventaire relu, jamais par les clics. Rien pris ni cliqué : le motif du dernier coffre."""
        taken, wanted = sum(entry["count"] for entry in self.done), self.goal.quantity
        if not taken and self.click is None:
            raise _Stop("blocked", self.problem or "chest_unreachable")
        item = self.goal.item
        try:
            after = self._pack()
        except Uncertain as error:
            if isinstance(error, Stopped) or getattr(error, "code", "") in EMERGENCY:
                raise
            raise _Stop("uncertain", "gain_unproven", taken=taken, detail=str(error)) from error

        def held(reading):
            return sum(cell[1] for cell in reading.slots if cell and cell[0] == item)
        unread = [sum(cell is False for cell in reading.slots) for reading in (self.before, after)]
        self.gain = held(after) - held(self.before)
        produced = _items(Counter({item: max(0, self.gain)}))
        if self.gain < taken or unread[1] < unread[0]:  # une case enfin lue compterait à tort comme un gain
            raise _Stop("uncertain", "gain_unproven", taken=taken, unread_cells=unread)
        if self.gain >= wanted:
            raise _Stop("succeeded", "looted", produced=produced, problem=self.problem)
        raise _Stop("blocked", self.problem or "quantity_not_reached", produced=produced,
                    missing=_items(Counter({item: wanted - self.gain})))


class _Found(Exception):
    """Interne : la recherche a trouvé un coffre autorisé ; la phase ``choose`` prend la suite."""


def run_wreck_goal(env, goal, *, max_seconds=1800.0, poll=1.0):
    """Seule entrée de ce but (``goals.run_goal``) ; même forme de compte rendu que les autres. Invalide : aucune
    lecture."""
    try:
        run = WreckRun(parse_wreck_goal(goal, env.config), env, max_seconds=max_seconds, poll=poll)
    except Uncertain as error:
        return GoalReport("blocked", "invalid_goal", evidence={"detail": str(error)})
    return run.run()


__all__ = ["KIND", "WreckGoal", "WreckRun", "announce_wreck", "parse_wreck_goal", "run_wreck_goal"]
