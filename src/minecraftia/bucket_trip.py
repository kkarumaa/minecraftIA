"""Usages internes du seau d'eau (SEA-02, LAV-02, docs/eau-et-bateaux.md, tâche C2), en simulation seulement : éteindre
un joueur en feu, neutraliser la lave d'un passage, puis reprendre l'eau. ``Crossing`` porte un ``BucketUse`` et lui
passe la main ; chaque pas est une capacité existante (``hold_item``, ``empty_bucket``, ``fill_bucket``, ``scan_area``,
``walk_segment``), une seule impulsion et sa preuve à la fois, jamais renvoyée une fois partie. Aucune lave n'est versée
ici : ``WATER`` est le seul fluide nommé.

**Où verser.** Une eau qui coule pousse le joueur dans son sens, accroupi ou non.

- *Lave* : l'eau est versée au dernier bloc de sol avant la lave, le joueur restant ``STAND`` cases en arrière, sur la
  même ligne. La source est donc toujours **entre lui et la lave** : si le courant l'atteint, il l'en éloigne. À cette
  distance la source reste à portée, et l'eau couvre la lave avant de revenir vers lui.
- *Feu* : l'eau est versée dans la case des pieds, loin de toute lave et de tout trou, ses quatre côtés libres. Elle
  s'étale pareillement de chaque côté : la poussée est nulle.
"""

import math
from dataclasses import dataclass

from .bucket import EVAPORATES, FILLED, PROOFS, RENEWED, SOURCES
from .engine import MAX_SCAN_CELLS, WALK_ZONE_MARGIN
from .explore import LOOK_SECONDS
from .lava import FIRE_BLOCKS, burning_contact, margin_refusal, touching
from .lava_bridge import HOLD_SECONDS, MAX_GAPS, WALK_SECONDS, Bridge, Passage, carries
from .route import next_move, visible
from .state import Uncertain
from .swim import column_of
from .terrain import SOLID, floor_level, is_hazard
from .travel import aim_cells, sight, walker_view
from .water_map import DRY, LAVA, SIDES, WATER, column_state

# -- Constantes supposées, écrites de mémoire d'après le jeu vanilla, toutes « À QUALIFIER » en jeu ------------------
FLOW_REACH = 7  # cases, à plat, qu'une source d'eau peut atteindre
WASH_REACH = 5  # cases entre l'eau versée et la dernière lave neutralisée, reprise demandée aussitôt : mesuré
SLOPE = 4  # cases : distance à laquelle l'eau se détourne vers un trou ou une lave
STAND = 3  # cases entre le joueur et l'eau versée devant la lave
PUSH_ROOM = 4  # cases libres derrière le joueur : de quoi être poussé jusqu'au bout de l'eau
CALM = SLOPE + 1  # cases, autour d'un joueur qui verse à ses pieds, sans lave, eau ni trou connus
SURVEY_SECONDS = 10.0  # s : regards vers les cases que l'eau mouillera
DRAIN_SECONDS = 4.0  # s : écoulement de toute l'eau une fois la source reprise
POUR_SECONDS = TAKE_SECONDS = 2.0  # s : une demande, regard et preuve compris (0,9 à 1,5 mesurés)
TAKE_TRIES, TAKE_PAUSE = 4, 0.5  # demandes de reprise refusées **sans entrée**, et leur attente en s
MAX_CHECKS = 4  # balayages pour relire la lave neutralisée
MAX_DOUSE_MOVES, DOUSE_SECONDS, DOUSE_RADIUS = 3, 10.0, 12  # pas, s et cases pour gagner une place où s'éteindre
# Blocs qu'une eau qui coule arrache : morceaux du nom, entre deux « _ ».
FRAGILE = frozenset("torch redstone repeater comparator rail lever button tripwire wheat carrots potatoes beetroots "
                    "crops wart cocoa sapling candle".split())
# -------------------------------------------------------------------------------------------------------------------


def _apart(cell, other):
    return abs(cell[0] - other[0]) + abs(cell[2] - other[2])


# -- où verser --

def push_refusal(terrain, fluids, feet, side):
    """Motif qui interdit d'attendre en ``feet`` une eau versée du côté ``side``, ou ``None``. Le courant pousse à
    l'opposé : trois cases de large y sont connues et hors de la marge d'une lave, sur ``PUSH_ROOM`` cases (un mur
    arrête aussi bien). Aucune lave, eau ni trou connus à ``SLOPE`` cases ne peut y détourner l'eau."""
    x, y, z = feet
    for back in range(PUSH_ROOM + 1):
        for across in range(-SLOPE, SLOPE + 1):
            cell = x - side[0] * back + side[1] * across, y, z - side[1] * back + side[0] * across
            state = column_state(terrain, fluids, cell)
            if state in (LAVA, WATER, "hole", "hazard"):
                return "slope_near"
            if abs(across) <= 1 and state != "blocked" and (state != "walkable" or margin_refusal(
                    terrain, fluids, (cell, (cell[0], y + 1, cell[2]))) is not None):
                return "push_unproven"
    return None


def _only_fire(terrain, cell):
    """Feu sans autre danger, dont le sol n'est pas connu vide (le feu le cache souvent) : l'eau l'éteint et ne s'y
    détourne pas. C'est d'ordinaire lui qui a brûlé le joueur : l'écarter interdisait le seau (vu en jeu)."""
    x, y, z = cell
    floor, body, head = (terrain.get((x, y + up, z)) for up in (-1, 0, 1))
    return (body is not None and body.block in FIRE_BLOCKS and not is_hazard(getattr(head, "block", None))
            and (floor is None or floor.state == SOLID and not is_hazard(floor.block)))


def calm_refusal(terrain, fluids, feet):
    """Motif qui interdit de verser l'eau dans la case des pieds ``feet``, ou ``None``."""
    x, y, z = feet
    for dx in range(-CALM, CALM + 1):
        for dz in range(-CALM, CALM + 1):
            cell = x + dx, y, z + dz
            if (column_state(terrain, fluids, cell) in (LAVA, WATER, "hole", "hazard")
                    and not (abs(dx) + abs(dz) > 1 and _only_fire(terrain, cell))):
                return "slope_near"
    if any(column_state(terrain, fluids, (x + dx, y, z + dz)) != "walkable" for dx, dz in ((0, 0), *SIDES)):
        return "push_unproven"
    return "fragile_near" if fragile_near(terrain, feet) else None


def douse_allowed(report, view, name, args):
    """La demande sert-elle à éteindre le joueur, au point de passer devant ``fire_first`` ? ``report`` : compte rendu
    de la dernière réaction, finie par ``no_known_water`` sur un sol sûr ; ``view`` : ``FireMap`` de la lecture
    courante. Le joueur y est posé sur un sol sûr (ni contact, ni marge d'une lave) et aucune eau connue n'y est
    accessible : une eau apprise depuis rend la main à la réaction, qui y mène sans rien verser. Seulement tenir le
    seau d'eau, ou verser l'eau dans la case des pieds."""
    if (not report or report.get("reason") != "no_known_water" or report.get("on_safe_ground") is not True
            or not isinstance(args, dict)):
        return False
    x, y, z = view.position
    if name == "hold_item":
        meant = args.get("item") == FILLED[WATER]
    else:
        meant = (name == "empty_bucket" and args.get("fluid") == WATER and args.get("underfoot") is True
                 and args.get("at") == [math.floor(x), floor_level(y), math.floor(z)])
    return meant and view.standing_safe() and view.to_water() is None


def fragile_near(terrain, at):
    """Un bloc connu que l'eau versée en ``at`` arracherait est-il à sa portée ?"""
    x, y, z = at
    for dx in range(-FLOW_REACH, FLOW_REACH + 1):
        for dz in range(abs(dx) - FLOW_REACH, FLOW_REACH - abs(dx) + 1):
            found = terrain.get((x + dx, y, z + dz))
            if (found is not None and found.state == SOLID and found.block is not None
                    and not FRAGILE.isdisjoint(found.block.rpartition(":")[2].split("_"))):
                return True
    return False


def thin_doubts(terrain, fluids, position, at):
    """Cases que l'eau versée en ``at`` mouillera, à regarder **en leur centre** avant de verser, les plus proches
    d'abord. Un regard passe à côté d'une torche ou d'un levier, et leur case passe alors pour vide : l'eau a emporté
    une torche ainsi, à six cases (vu en jeu). Une case pleine, cachée ou au-dessus d'une lave n'a rien à montrer."""
    x, y, z = at
    cells = [(x + dx, y, z + dz) for dx in range(-FLOW_REACH, FLOW_REACH + 1)
             for dz in range(abs(dx) - FLOW_REACH, FLOW_REACH - abs(dx) + 1)]
    here = math.floor(position[0]), y, math.floor(position[2])
    return tuple(cell for cell in sorted(cells, key=lambda cell: (_apart(cell, at), cell))
                 if cell != here and fluids.state((cell[0], y - 1, cell[2])) != LAVA
                 and ((found := terrain.get(cell)) is None or found.state != SOLID)
                 and visible(terrain, position, cell))


# -- passage de lave neutralisée --

@dataclass(frozen=True)
class Wash(Passage):
    """Passage dont la lave (``gaps``) est neutralisée par l'eau versée en ``pour``, le joueur étant en ``stand``. Les
    colonnes sont ensuite suivies comme celles d'un passage de blocs."""

    pour: tuple | None = None
    stand: tuple | None = None

    @property
    def seconds(self):
        walks = len(self.columns) + 2 * _apart(self.start, self.stand)
        looks = 2 * (len(self.gaps) + 1)  # deux lectures concordantes de chaque lave neutralisée, et du bord
        return (HOLD_SECONDS + WALK_SECONDS * walks + SURVEY_SECONDS + POUR_SECONDS + TAKE_SECONDS
                + DRAIN_SECONDS + LOOK_SECONDS * looks)


def wash_refusal(terrain, fluids, wash, goal=None):
    """Motif qui interdit de neutraliser la lave de ``wash``, ou ``None``. ``goal`` : case que le but demande ; une lave
    à puiser ne doit jamais être neutralisée."""
    if _apart(wash.pour, wash.gaps[-1]) > WASH_REACH:
        return "too_far"
    if goal is not None and fluids.state(goal) == LAVA and _apart(goal, wash.pour) <= FLOW_REACH + 1:
        return "goal_cell"
    x, y, z = wash.pour
    if any(fluids.state((x + dx, y, z + dz)) == WATER for dx, dz in SIDES):
        return "water_near"  # une source voisine : l'eau versée ne se reprendrait peut-être pas
    if fragile_near(terrain, wash.pour):
        return "fragile_near"
    away = wash.pour[0] - wash.stand[0], wash.pour[2] - wash.stand[2]
    return push_refusal(terrain, fluids, wash.stand, (away[0] // STAND, away[1] // STAND))


class Ways:
    """Passages permis à la recherche de ``travel.plan_bridge`` : ``blocks`` (``Bridge`` ou ``None``) et le seau. Pour
    une même arrivée, le moins long en durée estimée ; à durée égale, les blocs."""

    def __init__(self, blocks, goal):
        self.blocks, self.goal = blocks, goal

    def allows(self, cell):
        return "no_blocks" if self.blocks is None else self.blocks.allows(cell)

    def washes(self, terrain, fluids, node, safe):
        def source(cell):
            return None if fluids.get(cell).identifier == SOURCES[LAVA] else "not_a_source"

        for found in Bridge(FILLED[WATER], MAX_GAPS, source).passages(terrain, fluids, node, safe):
            row = [(found.start[0], found.start[2]), *found.columns]
            before = row[row.index((found.gaps[0][0], found.gaps[0][2])) - 1]
            side = found.columns[0][0] - found.start[0], found.columns[0][1] - found.start[2]
            pour = before[0], found.feet, before[1]
            stand = pour[0] - STAND * side[0], found.feet, pour[2] - STAND * side[1]
            wash = Wash(found.start, found.end, found.columns, found.gaps, found.item, pour, stand)
            if wash_refusal(terrain, fluids, wash, self.goal) is None:
                yield wash

    def passages(self, terrain, fluids, node, safe):
        best = {}
        for passage in (*(() if self.blocks is None else self.blocks.passages(terrain, fluids, node, safe)),
                        *self.washes(terrain, fluids, node, safe)):
            known = best.get(passage.end)
            if known is None or passage.seconds < known.seconds:
                best[passage.end] = passage
        yield from best.values()


def to_reread(terrain, fluids, wash):
    """Cases de sol à viser avant de s'engager : sol du passage qui n'est pas prouvé plein, et sol des cases, à hauteur
    des pieds, dont l'eau versée a effacé la preuve « sans fluide », voisines comprises."""
    feet, found = wash.feet, []
    for x, z in ((wash.start[0], wash.start[2]), *wash.columns):
        if not carries(terrain, fluids, (x, feet - 1, z)):
            found.append((x, feet - 1, z))
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                body = terrain.get((x + dx, feet, z + dz))
                if (fluids.state((x + dx, feet, z + dz)) != DRY
                        and not (body is not None and body.state == SOLID and not body.contradictions)):
                    found.append((x + dx, feet - 1, z + dz))
    return tuple(dict.fromkeys(found))


# -- cartes --

def forget_flow(fluids, before, at):
    """Eau lue depuis le versement en ``at`` (``before`` : eau connue avant), la source étant **prouvée reprise** : ces
    cases redeviennent inconnues, jamais « sèches ». Un regard devra les prouver de nouveau."""
    for cell in [cell for cell, seen in fluids.cells.items()
                 if seen.kind == WATER and cell not in before and _apart(cell, at) <= FLOW_REACH + 1]:
        del fluids.cells[cell]
    fluids.drop_deduced([cell for cell in fluids.deduced if _apart(cell, at) <= FLOW_REACH + 1])  # D10


def doubt_flow(fluids, at):
    """Eau restée en ``at`` : elle coule peut-être partout autour. Aucune case proche n'est plus prouvée sans fluide."""
    for cell in [cell for cell, seen in fluids.cells.items()
                 if seen.kind == DRY and cell[1] <= at[1] and _apart(cell, at) <= FLOW_REACH + 1]:
        del fluids.cells[cell]


# -- enchaînement --

class BucketUse:
    """Usages du seau d'un but. ``left`` : eau versée et non reprise ; ``off`` : motif qui écarte le seau pour la suite
    du but. L'arrêt d'urgence, le focus perdu et l'effet resté incertain arrêtent le but : rien ne suit."""

    def __init__(self, trip):
        self.trip = trip
        self.off, self.left, self.uses = None, None, []
        self.job, self.stage, self.checks = None, "", 0
        self.before, self.burnt = frozenset(), False

    def report(self):
        """``bucket_uses`` : usages tentés et leur issue ; ``water_left`` : case de l'eau restée en place, ``proven``
        faux si elle n'y est que peut-être."""
        return {**({"bucket_uses": [dict(entry) for entry in self.uses]} if self.uses else {}),
                **({"water_left": dict(self.left)} if self.left is not None else {})}

    def refusal(self, reading):
        """Motif qui interdit d'employer le seau d'eau, ou ``None``. Lecture seule."""
        env = self.trip.run.env
        if self.left is not None:
            return "water_left"
        if self.off is not None:
            return self.off
        dimension = getattr(reading, "dimension", None)
        if dimension in EVAPORATES:
            return "evaporates"
        if not isinstance(dimension, str):
            return "dimension_unknown"
        offered, carried = getattr(env, "bucket_offered", None), getattr(env, "water_bucket", None)
        if (not callable(offered) or not callable(carried) or not callable(getattr(env, "wait", None))
                or getattr(env, "fluids", None) is None or not offered()):
            return "bucket_unavailable"
        return None if carried() else "no_water_bucket"

    # -- pas --

    def _act(self, name, args):
        """Un pas : ``(issue, compte rendu du seau)``. Un effet incertain est relu aussitôt, sans entrée. Interruption
        ou effet toujours incertain : le but s'arrête."""
        from .travel_run import _stop, fire_first  # import tardif : ``travel_run`` importe ce module

        run, trip = self.trip.run, self.trip
        run.actions += 1
        outcome = run.env.propose(name, args)
        self.burnt = fire_first(outcome)
        found = self._note(name, args, outcome)
        reconcile, unsent = getattr(run.env, "reconcile", None), outcome.status == "refused"
        if outcome.status == "uncertain" and not trip.cut and callable(reconcile):
            outcome = reconcile()
            found = self._note("reconcile", {}, outcome)
        if name == "empty_bucket" and (unsent or found.get("reason") == "no_effect"):
            self.left = None  # rien n'est parti, ou il est prouvé que rien n'a changé
        if trip.cut or outcome.status == "uncertain":
            uncertain = outcome.status == "uncertain"
            raise _stop("uncertain" if uncertain else "blocked", "effect_unverified" if uncertain else trip.cut,
                        step=name, code=trip.cut or outcome.code, engine_reason=outcome.reason, bucket=dict(found),
                        **({"water_left": dict(self.left)} if self.left is not None else {}))
        return outcome, found

    def _note(self, name, args, outcome):
        from .travel_run import EMERGENCY

        found = outcome.data.get("bucket") if isinstance(outcome.data, dict) else None
        found = found if isinstance(found, dict) else {}
        reason, run = found.get("reason"), self.trip.run
        self.trip.cut = outcome.code if outcome.code in EMERGENCY else reason if reason in EMERGENCY else False
        run.steps.append({"n": run.actions, "name": name, "args": args, "status": outcome.status,
                          **({} if outcome.status == "confirmed" else {"reason": outcome.reason}),
                          **({"bucket": {"status": found.get("status"), "reason": reason}} if found else {})})
        return found

    def _pour(self, at, **options):
        """Verse l'eau en ``at`` : ``None`` si elle y est prouvée, sinon le motif. Dès la demande et jusqu'à preuve du
        contraire, l'eau est comptée comme restée là."""
        self.before = frozenset(cell for cell, seen in self.trip.run.env.fluids.cells.items() if seen.kind == WATER)
        self.left = {"at": list(at), "proven": False}
        outcome, found = self._act("empty_bucket", {"at": list(at), "fluid": WATER, **options})
        if outcome.status == "confirmed":
            self.left["proven"] = True
            return None
        return found.get("reason") or "engine_refused"

    def _take(self, at, **options):
        """Reprend l'eau : ``None`` si elle est prouvée reprise, sinon le motif. Seule une demande refusée **sans
        entrée** (joueur encore poussé, source masquée) est refaite ; un clic parti ne l'est jamais."""
        code = "engine_refused"
        for index in range(TAKE_TRIES):
            if index:
                self.trip.run.env.wait(TAKE_PAUSE)
            outcome, found = self._act("fill_bucket", {"at": list(at), "fluid": WATER, **options})
            code = found.get("reason") or "engine_refused"
            if outcome.status == "confirmed":
                if found.get("proof") == PROOFS[RENEWED]:
                    return "water_renewed"  # une source est toujours là : elle est signalée
                # ``fluid_present`` ne le dit pas : un reste qui coule encore y compte (eau reprise jugée laissée, vu
                # en jeu).
                self.left = None
                return None
            if outcome.status != "refused" or self.burnt:
                break
        return code

    # -- lave --

    def closed(self, code):
        """Le passage en cours finit avec ``code`` (``None`` : franchi)."""
        if self.uses and self.job is not None:
            self.uses[-1]["status"] = code or "crossed"
        self.job = None
        if code not in (None, "on_fire"):
            self.off = code

    def wash(self, passage):
        """Un pas de la neutralisation, avant tout pas sur le passage. Faux : rien à faire, ou lave relue neutralisée
        et joueur au départ."""
        if not isinstance(passage, Wash):
            return False
        if self.job is not passage:
            self.job, self.stage, self.checks = passage, "retreat", 0
            self.uses.append({"use": "lava", "at": list(passage.pour), "status": "started"})
        if self.stage == "done":
            return False
        code = getattr(self, f"_{self.stage}")(passage)
        if code is not None:
            self.trip._close_passage(code)
        return True

    def _walk(self, cell):
        """Marche ordinaire jusqu'à la colonne de ``cell`` : ``None`` si le joueur y est relu."""
        code = self.trip._passage_act("walk_segment", {"to": [cell[0], cell[2]]})
        position = self.trip._position()
        if code is None and (position is None or column_of(position) != (cell[0], cell[2])):
            code = "stand_missed"
        return code

    def _retreat(self, wash):
        code, self.stage = self._walk(wash.stand), "survey"
        return code

    def _survey(self, wash):
        """Regarde ce que l'eau emporterait ; ``wash_refusal`` en juge ensuite, avant de verser."""
        env, self.stage = self.trip.run.env, "splash"
        position = self.trip._position()
        cells = () if position is None else thin_doubts(env.terrain, env.fluids, position, wash.pour)
        for index in range(0, len(cells), MAX_SCAN_CELLS):
            targets = [list(cell) for cell in cells[index:index + MAX_SCAN_CELLS]]
            code = self.trip._passage_act("scan_area", {"targets": targets, "water": True})
            if code is not None:
                return code
        return None

    def _splash(self, wash):
        """Verser puis reprendre **aussitôt**, en un tour : le courant pousse le joueur 0,7 s après le versement et le
        met hors de portée vers 2 s, alors que la reprise prend 1 s, assez pour que l'eau atteigne ``WASH_REACH`` cases
        (mesuré en jeu, 2026-12-25). Attendre l'écoulement laissait l'eau en place."""
        from .travel_run import OnFire

        env = self.trip.run.env
        code = wash_refusal(env.terrain, env.fluids, wash)
        if code is not None:
            return code
        self.trip.run._survival_guard("empty_bucket")
        code = self._pour(wash.pour)
        if code is None:
            code = self._take(wash.pour)
        if self.left is not None:
            doubt_flow(env.fluids, wash.pour)
            self.uses[-1]["reason"], code = code, "water_left"
        if self.burnt:
            raise OnFire
        if code is None:
            env.wait(DRAIN_SECONDS)
            forget_flow(env.fluids, self.before, wash.pour)
            self.stage = "check"
        return code

    def _check(self, wash):
        """Relit la lave et les cases mouillées. Une lave ne devient un sol qu'après deux lectures concordantes du bloc
        qui l'a remplacée (``TerrainMap`` : un bloc lu dans une case connue vide reste d'abord douteux)."""
        env = self.trip.run.env
        cells = to_reread(env.terrain, env.fluids, wash)
        if not cells:
            self.stage = "back"
            return None
        if self.checks >= MAX_CHECKS:
            solid = all(carries(env.terrain, env.fluids, cell) for cell in wash.gaps)
            return "passage_unproven" if solid else "lava_not_neutralised"
        self.checks += 1
        position = self.trip._position()
        targets, _covered = ((), ()) if position is None else aim_cells(env.terrain, position, cells)
        if not targets:
            return "passage_unseen"
        return self.trip._passage_act("scan_area", {"targets": [list(cell) for cell in targets], "water": True})

    def _back(self, wash):
        code, self.stage = self._walk(wash.start), "done"
        return code

    # -- feu --

    def douse(self):
        """Joueur en feu sur un sol sûr, sans eau connue accessible : verser l'eau à ses pieds, prouver l'extinction,
        reprendre l'eau. Un refus porte son motif dans ``bucket_uses`` et laisse le but continuer."""
        code = self.refusal(self.trip._reading())
        self.uses.append({"use": "fire", "status": code or "started"})
        if code is None:
            self.uses[-1]["status"] = self._put_out() or "extinguished"

    def _put_out(self):
        from .travel_run import _stop

        trip, env = self.trip, self.trip.run.env
        began = env.now()
        for index in range(MAX_DOUSE_MOVES + 1):
            position = trip._position()
            if position is None or abs(position[1] - floor_level(position[1])) > 0.05:
                return "unknown_ground"
            feet = math.floor(position[0]), floor_level(position[1]), math.floor(position[2])
            code = calm_refusal(env.terrain, env.fluids, feet)
            if code is None:
                break
            move = self._calm_move(position, feet)
            if move is None:
                return code
            if index == MAX_DOUSE_MOVES or env.now() - began > DOUSE_SECONDS:
                return "calm_not_reached"
            if self._act(move[0], {"to": move[1]})[0].status != "confirmed":
                return "calm_not_reached"
        if self._act("hold_item", {"item": FILLED[WATER]})[0].status != "confirmed":
            return "bucket_not_held"
        code = self._pour(feet, underfoot=True)
        if code is not None:
            return code
        self.uses[-1]["at"] = list(feet)
        position = trip._position()
        out = (position is not None and bool(touching(env.fluids, position, WATER))
               and burning_contact(env.terrain, env.fluids, position) is None)
        trip.burning()  # joueur lu dans l'eau : le backend oublie le contact retenu avant que l'eau soit reprise
        self.uses[-1]["extinguished"] = out
        code = self._take(feet, underfoot=True)
        if self.left is not None:
            # Debout dans un bloc d'eau, tête dehors : ce n'est pas une nage. Le but s'arrête et rend la position.
            doubt_flow(env.fluids, feet)
            self.uses[-1].update(status="water_left", reason=code)
            raise _stop("blocked", "water_left", water_left=dict(self.left),
                        detail="L'eau versée pour éteindre le joueur n'a pas été reprise.")
        env.wait(DRAIN_SECONDS)
        forget_flow(env.fluids, self.before, feet)
        target = sight(position or (feet[0] + 0.5, feet[1], feet[2] + 0.5), (feet[0], feet[1] - 1, feet[2]),
                       float(feet[1]))
        if target is not None:  # case des pieds prouvée de nouveau sans fluide
            self._act("scan_area", {"targets": [list(target)], "water": True})
        return None if out else "fire_unproven"

    def _calm_move(self, position, feet):
        """Pas de marche vers la place connue la plus proche où verser l'eau sans être poussé, ou ``None``."""
        env = self.trip.run.env
        zone = getattr(env.config, "zone", None)
        try:
            return next_move(
                walker_view(env.terrain, env.fluids, position), position, feet, reach=0.0, radius=DOUSE_RADIUS,
                steps=False, contains=None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN)),
                arrive=lambda point: calm_refusal(
                    env.terrain, env.fluids, (math.floor(point[0]), feet[1], math.floor(point[2]))) is None)
        except Uncertain:
            return None


__all__ = ["BucketUse", "Wash", "Ways", "calm_refusal", "doubt_flow", "douse_allowed", "forget_flow",
           "fragile_near", "push_refusal", "to_reread", "wash_refusal"]
