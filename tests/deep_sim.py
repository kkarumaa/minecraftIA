"""Eau profonde simulée (tâche D10) : ce que F3 montrerait d'un regard sur une ``CaveWorld``, sur une seule trame. Les
cartes des tests s'apprennent par ces lectures, jamais à la main. De mémoire, **à qualifier** : la ligne de fluide nomme
la première case de fluide du regard, ou le bloc visé avec ``minecraft:empty`` ; dans l'eau, la case de l'œil."""

from types import SimpleNamespace

from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_target import aim_angles
from minecraftia.screen_track import TrackReading
from minecraftia.terrain import PROBE_RANGE, STANDING_EYE, direction, traversed
from minecraftia.water_map import EMPTY_FLUID
from test_water_map import field
from water_sim import DIMENSION, STONE, WATER_ID

SHORE = (99.5, 65.0, 100.5)  # pieds sur la rive, au bord de l'eau qui commence en x = 100


def box(xs, ys, zs):
    return {(x, y, z) for x in xs for y in ys for z in zs}


def eye_of(position):
    return position[0], position[1] + STANDING_EYE, position[2]


def glance(world, position, yaw, pitch, *, block=True):
    """Champs de ``F3Reading`` d'un regard ; ``block`` faux : ligne du bloc visé illisible."""
    eye, ray = eye_of(position), direction(yaw, pitch)
    hit = fluid = None
    gone = 0.0
    for cell, length in traversed(eye, ray, PROBE_RANGE):
        low = eye[1] + min(ray[1] * gone, ray[1] * (gone + length))
        gone += length
        if world.solid(*cell):
            hit = cell
            break
        if fluid is None and low < world._top(*cell):
            fluid = cell, WATER_ID
    if fluid is None and hit is not None:
        fluid = hit, EMPTY_FLUID
    return SimpleNamespace(target_fluid=field(fluid), target_block=field(hit if block else None),
                           position=field(tuple(position)), yaw=field(yaw), pitch=field(pitch),
                           dimension=field(DIMENSION))


def learn(world, terrain, fluids, cells, *, position=SHORE, block=True, names=None, at=1.0):
    """Un regard de ``position`` vers chaque case. ``fluids`` à ``None`` : lectures réduites, terrain seul."""
    for cell in cells:
        yaw, pitch = aim_angles(position, cell, 0.0)
        seen = glance(world, position, yaw, pitch)
        hit = seen.target_block.value
        if hit is not None:
            terrain.probe(eye_of(position), yaw, pitch, hit, (names or {}).get(hit, STONE), at)
        if fluids is not None:
            fluids.record(seen if block else glance(world, position, yaw, pitch, block=False), at)
            fluids.drop_blocks(terrain)


class LookTracker:
    """Lecture réduite de F3 du regard courant : bloc visé et identifiant, sans fluide."""

    def __init__(self, world, names):
        self.world, self.names, self.layout, self.seq = world, names, None, 0

    def read(self):
        world = self.world
        world.clock.advance(0.02)
        world.run()
        self.seq += 1
        at = world.clock()
        hit = glance(world, tuple(world.position), world.yaw, world.pitch).target_block.value

        def ok(value):
            return Field.valid(value, Source.SCREEN, 1.0, at)
        unknown = Field.unknown(Quality.UNREADABLE, at)
        return TrackReading(ok(tuple(world.position)), ok(world.yaw), ok(world.pitch),
                            unknown if hit is None else ok(hit), unknown,
                            unknown if hit is None else ok(self.names.get(hit, STONE)), at, self.seq)
