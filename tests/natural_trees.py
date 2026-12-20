"""Arbres naturels simulés : formes proches des générateurs de Minecraft 1.20 (écrites de mémoire, à confronter au jeu)
et monde à relief (``NaturalEnv``) où la carte du terrain part vide, sauf sous le joueur. Aucune fenêtre."""

import math
import random
from dataclasses import replace

from minecraftia.block_break import parse_breaking
from minecraftia.goals import Outcome
from minecraftia.state import Zone
from minecraftia.terrain import STANDING_EYE, TerrainMap, _box_entry, direction, traversed
from test_harvest_run import LEAVES, LOG
from test_tree_run import BASE, PillarEnv

GROUND = "minecraft:grass_block"
VINE = "minecraft:vine"
HALF = 0.3
SIDES = ((1, 0), (-1, 0), (0, 1), (0, -1))


class Grower:
    """Arbre en construction ; une bûche remplace une feuille, jamais l'inverse."""

    def __init__(self, seed, base=BASE):
        self.rng, self.blocks, (self.x, self.y, self.z) = random.Random(seed), {}, base

    def rand(self, bound):
        return self.rng.randrange(bound)

    def log(self, x, y, z):
        self.blocks[(x, y, z)] = LOG

    def leaf(self, x, y, z):
        if y > self.y:
            self.blocks.setdefault((x, y, z), LEAVES)

    def row(self, x, y, z, radius, skip=lambda dx, dz: False, wide=0):
        for dx in range(-radius, radius + 1 + wide):
            for dz in range(-radius, radius + 1 + wide):
                if not skip(max(dx - wide, -dx) if wide else abs(dx), max(dz - wide, -dz) if wide else abs(dz)):
                    self.leaf(x + dx, y, z + dz)

    def blob(self, x, y, z, radius=2, height=3):
        for i in range(0, -height - 1, -1):
            r = max(radius - 1 - int(i / 2), 0)
            self.row(x, y + i, z, r, lambda dx, dz, r=r, i=i: dx == r and dz == r and (self.rand(2) == 0 or i == 0))

    def straight(self, height):
        for dy in range(height):
            self.log(self.x, self.y + dy, self.z)

    def vines(self, share=0.25):
        for (x, y, z) in [b for b, name in self.blocks.items() if name == LEAVES]:
            dx, dz = SIDES[self.rand(4)]
            if (x + dx, y, z + dz) not in self.blocks and self.rng.random() < share:
                for down in range(1 + self.rand(4)):
                    if (x + dx, y - down, z + dz) in self.blocks or y - down < self.y:
                        break
                    self.blocks[(x + dx, y - down, z + dz)] = VINE

    def line(self, start, end):
        steps = max(abs(b - a) for a, b in zip(start, end, strict=True))
        for i in range(steps + 1):
            self.log(*(math.floor(a + 0.5 + (b - a) * (i / steps if steps else 0)) for a, b in
                       zip(start, end, strict=True)))


def oak(g):
    height = 4 + g.rand(3)
    g.straight(height)
    g.blob(g.x, g.y + height, g.z)


def birch(g):
    height = 5 + g.rand(3)
    g.straight(height)
    g.blob(g.x, g.y + height, g.z)


def swamp_oak(g):
    height = 5 + g.rand(4)
    g.straight(height)
    g.blob(g.x, g.y + height, g.z, 3)
    g.vines()


def jungle(g):
    height = 4 + g.rand(9)
    g.straight(height)
    g.blob(g.x, g.y + height, g.z)
    g.vines()


def spruce(g):
    height, radius = 5 + g.rand(3) + g.rand(2), 2 + g.rand(2)
    offset, foliage = g.rand(3), max(4, height - 1 - g.rand(2))
    g.straight(height)
    r, limit, reset = g.rand(2), 1, 0
    for dy in range(offset, -foliage - 1, -1):
        g.row(g.x, g.y + height + dy, g.z, r, lambda dx, dz, r=r: dx == r and dz == r and r > 0)
        if r >= limit:
            r, reset, limit = reset, 1, min(limit + 1, radius)
        else:
            r += 1


def acacia(g):
    height = 5 + g.rand(3) + g.rand(3)
    turn, left, (dx, dz) = height - g.rand(4) - 1, 3 - g.rand(3), SIDES[g.rand(4)]
    x, z, top = g.x, g.z, 0
    for dy in range(height):
        if dy >= turn and left > 0:
            x, z, left = x + dx, z + dz, left - 1
        g.log(x, g.y + dy, z)
        top = g.y + dy + 1

    def canopy(x, y, z, extra):
        g.row(x, y - 1, z, 2 + extra, lambda a, b, r=2 + extra: a == r and b == r and r > 0)
        g.row(x, y, z, 1 + extra, lambda a, b: a > 1 and b > 1)
    canopy(x, top, z, 1)
    ex, ez = SIDES[g.rand(4)]
    if (ex, ez) != (dx, dz):
        start, left, x, z, top = turn - g.rand(2) - 1, 1 + g.rand(3), g.x, g.z, None
        for dy in range(start, height):
            if left <= 0:
                break
            left -= 1
            if dy >= 1:
                x, z = x + ex, z + ez
                g.log(x, g.y + dy, z)
                top = g.y + dy + 1
        if top is not None:
            canopy(x, top, z, 0)


def dark_oak(g):
    height = 6 + g.rand(3) + g.rand(2)
    turn, left, (dx, dz) = height - g.rand(4), 2 - g.rand(3), SIDES[g.rand(4)]
    x, z, top = g.x, g.z, g.y + height - 1
    for dy in range(height):
        if dy >= turn and left > 0:
            x, z, left = x + dx, z + dz, left - 1
        for ax in (0, 1):
            for az in (0, 1):
                g.log(x + ax, g.y + dy, z + az)
    for ax in range(-1, 3):
        for az in range(-1, 3):
            if (ax in (-1, 2) or az in (-1, 2)) and g.rand(3) == 0:
                for down in range(g.rand(3) + 2):
                    g.log(g.x + ax, top - down - 1, g.z + az)
    for dy, radius in ((-1, 2), (0, 3), (1, 2)):
        g.row(x, top + dy, z, radius, lambda a, b, r=radius: a == r and b == r, wide=1)


def fancy_oak(g):
    total = 3 + g.rand(12) + 2
    trunk = math.floor(total * 0.618)
    tops = [(g.x, g.y + total - 5, g.z, g.y + trunk)]
    for level in range(total - 5, -1, -1):
        if level < total * 0.3:
            continue
        half, away = total / 2, total / 2 - level
        shape = 0.0 if abs(away) >= half else 0.5 * math.sqrt(half * half - away * away)
        reach, angle = shape * (g.rng.random() + 0.328), g.rng.random() * 2 * math.pi
        x, z = math.floor(g.x + reach * math.sin(angle) + 0.5), math.floor(g.z + reach * math.cos(angle) + 0.5)
        y = g.y + level - 1
        foot = min(g.y + trunk, math.floor(y - math.hypot(x - g.x, z - g.z) * 0.381))
        tops.append((x, y, z, foot))
    g.line((g.x, g.y, g.z), (g.x, g.y + trunk, g.z))
    for x, y, z, foot in tops:
        if foot - g.y >= total * 0.2 and (x, y, z) != (g.x, foot, g.z):
            g.line((g.x, foot, g.z), (x, y, z))
    for x, y, z, foot in tops:
        if foot - g.y >= total * 0.2:
            for dy in range(5):
                r = 2 + (dy not in (0, 4))
                g.row(x, y + dy, z, r, lambda a, b, r=r: (a + 0.5) ** 2 + (b + 0.5) ** 2 > r * r)


def cherry(g):
    """Une à trois têtes : le tronc s'arrête à la branche la plus haute, sauf s'il porte la troisième (essai en jeu du
    2026-12-19 : tronc de 4, branche de 6)."""
    height, heads = 7 + g.rand(2), 1 + g.rand(3)
    first, second = height - 5 + g.rand(2), height - 5 + g.rand(2)
    second += second >= first
    top = height if heads == 3 else max(first, second) + 1 if heads == 2 else first + 1
    g.straight(top)
    ends = [(g.x, g.y + top, g.z)] if heads == 3 else []
    side = g.rand(4)
    for (dx, dz), low in ((SIDES[side], first), (SIDES[side ^ 1], second))[:min(heads, 2)]:
        end = height - 2 + g.rand(2)
        long = low < top - 1 or end < low
        out, x, y, z = 2 + g.rand(3) + long, g.x, g.y + low, g.z
        for _ in range(2 if long else 1):
            x, z, out = x + dx, z + dz, out - 1
            g.log(x, y, z)
        while out > 0 or y != g.y + end:
            rise = abs(g.y + end - y)
            if g.rng.random() < rise / (rise + out):
                y += 1 if y < g.y + end else -1
            else:
                x, z, out = x + dx, z + dz, out - 1
            g.log(x, y, z)
        ends.append((x, y + 1, z))
    cherry_crown(g, ends)


def cherry_crown(g, ends):
    for x, y, z in ends:
        for dy, r in ((2, 1), (1, 2), (0, 3), (-1, 3), (-2, 2)):
            def skip(a, b, r=r, dy=dy):
                if dy == -1 and r in (a, b) and g.rand(4) == 0:
                    return True
                corner = a == r and b == r
                return corner or a + b > 2 * r - 2 and g.rand(2) == 0 if r > 2 else corner and g.rand(2) == 0
            g.row(x, y + dy, z, r, skip)
            if dy < 0:  # feuilles qui pendent sous les bords
                for a, b in [(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1) if r in (abs(a), abs(b))]:
                    if (x + a, y + dy, z + b) in g.blocks and g.rand(6) == 0:
                        g.leaf(x + a, y + dy - 1, z + b)
                        if g.rand(3) == 0:
                            g.leaf(x + a, y + dy - 2, z + b)


def played_cherry(seed):
    """Les bûches du cerisier joué en jeu le 2026-12-19 (dix, une branche) ; feuillage au hasard."""
    g = Grower(seed)
    for dy, dz in ((0, 0), (1, 0), (2, 0), (3, 0), (3, 1), (4, 1), (4, 2), (4, 3), (4, 4), (5, 4)):
        g.log(g.x, g.y + dy, g.z + dz)
    cherry_crown(g, [(g.x, g.y + 6, g.z + 4)])
    return g.blocks


def mega_jungle(g):
    height = 10 + g.rand(3) + g.rand(12)
    for dy in range(height):
        for ax in (0, 1):
            for az in (0, 1):
                g.log(g.x + ax, g.y + dy, g.z + az)
    g.row(g.x, g.y + height, g.z, 2, wide=1)
    g.row(g.x, g.y + height - 1, g.z, 3, lambda a, b: a == 3 and b == 3, wide=1)
    level = height - 2 - g.rand(4)
    while level > height // 2:
        angle, x, z = g.rng.random() * 2 * math.pi, 0, 0
        for out in range(5):
            x, z = int(1.5 + math.cos(angle) * out), int(1.5 + math.sin(angle) * out)
            g.log(g.x + x, g.y + level - 3 + out // 2, g.z + z)
        g.row(g.x + x, g.y + level, g.z + z, 1)
        g.row(g.x + x, g.y + level - 1, g.z + z, 2, lambda a, b: a == 2 and b == 2)
        level -= 2 + g.rand(4)


def mega_spruce(g):
    height = 13 + g.rand(3) + g.rand(10)
    for dy in range(height):
        for ax in (0, 1):
            for az in (0, 1):
                g.log(g.x + ax, g.y + dy, g.z + az)
    for dy in range(6):
        g.row(g.x, g.y + height - dy, g.z, min(3, (dy + 1) // 2 + dy % 2), lambda a, b: a == 3 and b == 3, wide=1)


SPECIES = {name.__name__: name for name in (oak, birch, swamp_oak, jungle, spruce, acacia, dark_oak, fancy_oak, cherry,
                                            mega_jungle, mega_spruce)}


def grow(species, seed, base=BASE):
    grower = Grower(seed, base)
    SPECIES[species](grower)
    return grower.blocks


def flat(x, z):
    return 65


def slope(x, z):
    """Pente vers l'est : un bloc tous les deux blocs."""
    return 65 + (x - BASE[0]) // 2


def steep(x, z):
    """Pente vers le sud : un bloc à chaque bloc."""
    return 65 + (z - BASE[2])


def bumps(x, z):
    """Bosses et creux d'un bloc."""
    return 65 + (1 if (x * 7 + z * 13) % 9 == 0 and (x, z) != (BASE[0], BASE[2]) else 0) - ((x * 5 + z * 3) % 11 == 0)


GROUNDS = {"flat": flat, "slope": slope, "steep": steep, "bumps": bumps}


class NaturalEnv(PillarEnv):
    """``PillarEnv`` sur un relief ``ground(x, z)`` (hauteur des pieds), carte du terrain inconnue au départ. Une marche
    s'arrête avant un bloc ou un vide, comme accroupi, et l'apprend ; ``step_segment`` monte d'un bloc ou descend."""

    def __init__(self, blocks, *, ground=flat, start=(-3, 0), known_items=None, **options):
        x, z = BASE[0] + start[0], BASE[2] + start[1]
        while any((x + dx, ground(x, z) + up, z + dz) in blocks for up in (0, 1) for dx in (-1, 0, 1)
                  for dz in (-1, 0, 1)):  # un joueur ne se tient pas dans une feuille
            x, z = x + (start[0] > 0) - (start[0] < 0), z + (start[1] > 0) - (start[1] < 0)
        self.ground, self.known_items = ground, known_items
        super().__init__({b: name for b, name in blocks.items() if b[1] >= ground(b[0], b[2])},
                         position=(x + 0.5, float(ground(x, z)), z + 0.5), **options)
        self.config.zone = Zone((100.5, 65.0, 100.5), (70, 40, 70), (135, 120, 135), 60, 2)
        self.breaking = parse_breaking({"breaking": {"blocks": [LOG, LEAVES, VINE], "require_drop": False}},
                                       self.config.zone, ())
        self.terrain = TerrainMap()
        self.terrain.walked(self.position, self.clock)
        self.blocked = 0

    def solid(self, cell):
        return cell[1] < self.ground(cell[0], cell[2]) or self.blocks.get(cell) not in (None, VINE)

    def name(self, cell):
        return self.blocks.get(cell) or (GROUND if cell[1] < self.ground(cell[0], cell[2]) else None)

    def look(self):
        eye = (self.position[0], self.position[1] + STANDING_EYE, self.position[2])
        ray = direction(self.yaw, self.pitch)
        for cell, length in traversed(eye, ray, 20.0):
            if length > 1e-9 and self.name(cell) is not None and _box_entry(eye, ray, cell) is not None:
                return cell
        return None

    def target_identity(self):
        eye = (self.position[0], self.position[1] + STANDING_EYE, self.position[2])
        if self.target is None:
            self.terrain.clear_ray(eye, self.yaw, self.pitch, self.clock)
            return None
        name = self.name(self.target)
        self.terrain.probe(eye, self.yaw, self.pitch, self.target, name, self.clock)
        return self.target, name

    def scan(self, args):
        # ``TreeEnv.scan`` nomme par ``blocks`` et prend le reste pour de la pierre : sans effet sur les décisions
        return super().scan(args)

    def learn(self, cell):
        name = self.name(cell)
        self.terrain.observe(cell, "empty" if name is None else "solid", name, self.clock, "probe")

    def propose(self, name, args):
        if name == "walk_segment":
            return self.walk(args)
        if name == "step_segment":
            return self.step(args)
        outcome = super().propose(name, args)
        if name in ("pillar_up", "pillar_down"):
            self.target = self.look()  # même regard, autre hauteur
        return outcome

    def columns(self, x, z):
        return {(math.floor(x + a), math.floor(z + b)) for a in (-HALF + 1e-6, HALF - 1e-6)
                for b in (-HALF + 1e-6, HALF - 1e-6)}

    def walk(self, args):
        self.check_stop()
        self.log.append(("walk_segment", args))
        (x, y, z), feet = self.position, round(self.position[1])
        end = args["to"][0] + 0.5, args["to"][1] + 0.5
        steps = max(1, math.ceil(math.dist((x, z), end) / 0.05))
        for i in range(1, steps + 1):
            nx, nz = x + (end[0] - x) * i / steps, z + (end[1] - z) * i / steps
            under = self.columns(nx, nz)
            wall = [(cx, cy, cz) for cx, cz in under for cy in (feet, feet + 1) if self.solid((cx, cy, cz))]
            if wall or not any(self.solid((cx, feet - 1, cz)) for cx, cz in under):
                for cell in wall or [(cx, feet - 1, cz) for cx, cz in under]:
                    self.learn(cell)
                self.blocked += 1
                self.pickups()
                return Outcome("refused", "path_blocked : obstacle ou vide.", "precondition")
            self.position = (nx, y, nz)
            self.terrain.walked(self.position, self.clock)
            self.pickups()
        self.clock += 0.5
        self.target = self.look()
        return Outcome("confirmed")

    def step(self, args):
        self.check_stop()
        self.log.append(("step_segment", args))
        x, y, z = args["to"]
        feet, rise = round(self.position[1]), y - round(self.position[1])
        head = range(min(feet, y), max(feet, y) + 2)
        if (not -3 <= rise <= 1 or rise == 0 or not self.solid((x, y - 1, z))
                or any(self.solid((x, cy, z)) for cy in head if cy >= y)
                or rise > 0 and self.solid((math.floor(self.position[0]), feet + 2, math.floor(self.position[2])))):
            for cy in head:
                self.learn((x, cy, z))
            self.blocked += 1
            return Outcome("refused", "path_blocked : marche impossible.", "precondition")
        self.position = (x + 0.5, float(y), z + 0.5)
        self.terrain.walked(self.position, self.clock)
        self.clock += 0.8
        self.pickups()
        self.target = self.look()
        return Outcome("confirmed")

    def landing(self, block):
        x, y, z = block
        while not self.solid((x, y - 1, z)):
            y -= 1
        return x, y, z

    def break_block(self, block, args):
        before = len(self.drops)
        outcome = super().break_block(block, args)
        if args["block"] == VINE and outcome.status == "confirmed":
            del self.drops[before:]
        for drop in self.drops:  # un objet posé sur le bloc cassé tombe plus bas
            if not drop["taken"]:
                drop["at"] = self.landing(drop["at"])
        return outcome

    def read_player(self, source):
        """``known_items`` (``None`` : tous) : objets dont le dessin est appris ; un autre reste illisible dans la barre
        rapide tant que l'inventaire n'a pas été lu avec lui."""
        reading = super().read_player(source)
        if self.known_items is None:
            return reading
        if source == "full":
            self.known_items |= {cell[0] for cell in reading.slots if cell}
            return reading
        return replace(reading, slots=tuple(False if cell and cell[0] not in self.known_items else cell
                                            for cell in reading.slots))

    def logs_left(self):
        return sorted(block for block, name in self.blocks.items() if name == LOG)
