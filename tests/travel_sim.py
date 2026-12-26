"""Monde à rivières pour les trajets (tâche A4) : issues des capacités de nage au niveau du moteur, horloge simulée.
La physique et les gardes de la nage sont éprouvées par ``test_screen_swim`` ; ici, seules les décisions le sont. Les
durées sont inventées. ``leave_water`` suit la vraie préférence de berge (``swim.known_banks``)."""

import contextlib
import math
from types import SimpleNamespace

from minecraftia.goals import Outcome
from minecraftia.screen_target import aim_angles, eye_position
from minecraftia.screen_walk import swept_columns
from minecraftia.state import Uncertain, Zone
from minecraftia.swim import Shore, column_of, exit_banks, line_refusal, surface_level
from minecraftia.terrain import TerrainMap, direction, traversed
from minecraftia.travel import FLOAT_HEIGHT
from minecraftia.water_map import EMPTY_FLUID, FluidMap, crossed_down
from test_collect_run import PickupEnv

STONE, WATER_ID, LAVA_ID = "minecraft:stone", "minecraft:water", "minecraft:lava"
LEVEL, FLOAT = 64, 64.2
LOW, HIGH = 80, 121
ZONE = Zone((100.5, 65.0, 100.5), (80, 55, 80), (121, 80, 121), 20, 2)
START = (100.5, 65.0, 100.5)


def river(first, last, zs=range(LOW, HIGH + 1)):
    return {(x, z) for x in range(first, last + 1) for z in zs}


def report(status, reason, in_water=True, **extra):
    return {"status": status, "reason": reason, "in_water": in_water, "bank": None, **extra}


def failed(status, reason, in_water=True):
    return Outcome("failed", f"{status} : {reason}", "action_failed", {"swim": report(status, reason, in_water)})


class WaterActs:
    """À mêler à un ``GoalEnv`` simulé (``PickupEnv``). ``script`` : ``{capacité: [Outcome, ...]}`` rendus d'abord, à
    la place de l'effet ; ``unreadable`` : colonnes dont la ligne de fluide ne se lit jamais (étiquettes de l'herbe)."""

    water_id = WATER_ID  # ligne de fluide d'une eau regardée ; ``minecraft:flowing_water`` : elle coule

    def flood(self, water, *, box=(LOW, HIGH, LOW, HIGH), fluids=True, unreadable=(), lava=False):
        self.water, self.unreadable = set(water), set(unreadable)
        self.script, self.entry_banks, self.afloat, self.slow = {}, (), False, 0.0
        self.terrain = TerrainMap() if self.terrain is None else self.terrain
        self.fluids = FluidMap("minecraft:overworld")
        x0, x1, z0, z1 = box
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                wet = (x, z) in self.water
                for y in range(LEVEL - 2, LEVEL + 1):
                    if wet:
                        self.terrain.cleared((x, y, z), 1.0)
                    else:
                        self.terrain.placed((x, y, z), STONE, 1.0)
                for y in range(LEVEL + 1, LEVEL + 5):
                    if self.terrain.get((x, y, z)) is None:
                        self.terrain.cleared((x, y, z), 1.0)
                if fluids:
                    if wet:
                        self.fluids.observe((x, LEVEL, z), LAVA_ID if lava else WATER_ID, 1.0)
                    if (x, z) not in self.unreadable:
                        for y in range(LEVEL + 1, LEVEL + 4):
                            self.fluids.observe((x, y, z), EMPTY_FLUID, 1.0)

    def swim_offered(self):
        return True

    def names(self):
        return [name for name, _ in self.log]

    def observe(self):
        state = super().observe()
        state.reading.stationary, state.reading.phase = not self.afloat, getattr(self, "phase", "jour")
        return state

    def propose(self, name, args):
        if self.script.get(name):
            self.log.append((name, args))
            self.clock += 2.0
            found = self.script[name].pop(0)
            if isinstance(found, Exception):
                raise found
            return found
        if name in ("leave_water", "stay_afloat") and surface_level(self.terrain, self.fluids, self.position) is None:
            self.log.append((name, args))
            return Outcome("refused", "not_in_water : pas dans une eau vue.", "precondition",
                           {"swim": report("refused", "not_in_water", None)})
        if name in ("enter_water", "swim_segment", "leave_water", "stay_afloat", "look_afloat"):
            self.log.append((name, args))
            return getattr(self, f"_{name}")(args)
        if name == "scan_area" and args.get("water"):
            self.log.append((name, args))
            for cell in args["targets"]:
                with contextlib.suppress(Uncertain):  # sonde incohérente : le vrai balayage n'en apprend rien
                    self._look(tuple(cell))
            self.clock += 0.8 * len(args["targets"])
            return Outcome("confirmed")
        if name in ("walk_segment", "step_segment"):
            assert not self.afloat, "marche demandée dans l'eau"
            end = args["to"][0] + 0.5, args["to"][-1] + 0.5
            assert not swept_columns(self.position, end) & self.water, "marche dans l'eau"
            self.clock += 2.0
            outcome = super().propose(name, args)
            self.terrain.walked(self.position, self.clock)
            return outcome
        return super().propose(name, args)

    def _done(self, status, in_water, **extra):
        self.afloat = in_water
        return Outcome("confirmed", data={"swim": report(status, status, in_water, **extra)})

    def _enter_water(self, args):
        column, here = tuple(args["to"]), column_of(self.position)
        assert column in self.water and abs(column[0] - here[0]) + abs(column[1] - here[1]) == 1
        self.entry_banks = (Shore((column[0], LEVEL, column[1]), (here[0], round(self.position[1]), here[1]), "entry"),)
        self.position = (column[0] + 0.5, FLOAT, column[1] + 0.5)
        self.clock += 6.0
        return self._done("entered", True)

    def _swim_segment(self, args):
        column = tuple(args["to"])
        assert line_refusal(self.terrain, self.fluids, self.position, column, LEVEL) is None
        end = column[0] + 0.5, column[1] + 0.5
        self.clock += 3.0 + math.dist((self.position[0], self.position[2]), end) / 1.9 + self.slow
        self.position = (end[0], FLOAT, end[1])
        return self._done("arrived", True)

    def _leave_water(self, args):
        assert args["seconds"] >= 1
        level = surface_level(self.terrain, self.fluids, self.position)
        first = None if args.get("to") is None else tuple(args["to"])
        shores = exit_banks(self.terrain, self.fluids, self.position, level, self.entry_banks, first)
        if not shores:
            self.clock += args["seconds"]
            return failed("exit_failed", "no_known_bank")
        x, y, z = shores[0].feet
        self.position = (x + 0.5, float(y), z + 0.5)
        self.clock += 8.0
        return self._done("landed", False, bank=[x, y, z])

    def _stay_afloat(self, args):
        self.clock += args["seconds"]
        return self._done("afloat", True)

    def look_afloat_offered(self):
        return True

    def _look_afloat(self, args):
        """Depuis la surface, saut tenu : les yeux sont plus hauts que ceux d'un joueur qui coule."""
        assert self.afloat, "observation à la surface demandée à terre"
        for cell in args["targets"]:
            self._look(tuple(cell), (self.position[0], LEVEL + FLOAT_HEIGHT, self.position[2]))
        self.clock += 0.8 * len(args["targets"])
        return self._done("looked", True)

    def _look(self, target, feet=None):
        """Regard vers le centre de ``target`` : bloc visé (l'eau est traversée) et ligne de fluide, comme F3."""
        feet = feet or self.position
        eye = eye_position(feet)
        yaw, pitch = aim_angles(feet, target)
        hit = fluid = None
        for cell, _ in traversed(eye, direction(yaw, pitch), 20.0):
            wet = (cell[0], cell[2]) in self.water and LEVEL - 2 <= cell[1] <= LEVEL
            if fluid is None and wet:
                fluid = cell
            if cell[1] <= LEVEL and not wet:
                hit = cell
                break
        if hit is not None:
            self.terrain.probe(eye, yaw, pitch, hit, STONE, self.clock)
        else:
            self.terrain.clear_ray(eye, yaw, pitch, self.clock)
        seen, name = (fluid, self.water_id) if fluid is not None else (hit, EMPTY_FLUID)
        if seen is None or (seen[0], seen[2]) in self.unreadable:
            return
        self.fluids.observe(seen, name, self.clock)
        for cell in crossed_down(eye, yaw, pitch, seen):
            self.fluids.crossed(cell, self.clock)


class RiverEnv(WaterActs, PickupEnv):
    """Plaine au niveau 64, colonnes d'eau ``water`` ; ``GoalEnv`` complet, inventaire et objets au sol compris."""

    def __init__(self, water, *, position=START, bed=None, phase="jour", drops=(), scan=True, **options):
        super().__init__(position=position, terrain=False, drops=drops)
        self.config = SimpleNamespace(zone=ZONE, bed=bed)
        self.phase, self.scan = phase, scan
        self.flood(water, **options)

    def scan_offered(self):
        return self.scan

    def reconcile(self):
        self.log.append(("reconcile", {}))
        return failed("stopped", "damage")
