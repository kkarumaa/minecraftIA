"""Monde simulé en voxels pour la recherche d'une ressource (lot B du déplacement) : relief, arbres, pierre, eau, et
caméra simulée par lancer de rayon (bloc visé et fluide visé de F3, portée 20). Simulation seulement : aucune fenêtre,
aucune entrée."""

import math

from minecraftia.explore import LOOK_SECONDS, scan_plan
from minecraftia.terrain import STANDING_EYE, direction, traversed

REACH = 20.0
GRASS, DIRT, SAND, STONE = "minecraft:grass_block", "minecraft:dirt", "minecraft:sand", "minecraft:stone"
OAK, PLANKS, WATER = "minecraft:oak_log", "minecraft:oak_planks", "minecraft:water"
LEAVES = "minecraft:oak_leaves"
# Tags de blocs du client simulé (comme ``BlockTags.blocks``) : clé « ns:chemin ».
TAGS = {"minecraft:logs": frozenset({OAK, "minecraft:birch_log", "modded:ash_log"}),
        "minecraft:base_stone_overworld": frozenset({STONE, "minecraft:granite", "minecraft:deepslate"})}


def tags_of(tags):
    """``(bloc, tag) -> bool | None`` comme ``ScreenControl.block_tags`` (``None`` : tag inconnu)."""
    def block_tags(block, tag):
        members = tags.get(tag)
        return None if members is None else block in members
    return block_tags


class VoxelWorld:
    """Blocs pleins ``blocks`` (``{case: identifiant}``) et fluides ``fluids`` (``{case: identifiant}``). Le rayon du
    bloc visé traverse les fluides (mesure N0) ; le fluide visé est le premier fluide traversé."""

    def __init__(self, blocks=None, fluids=None):
        self.blocks = dict(blocks or {})
        self.fluids = dict(fluids or {})

    def ground(self, low=84, high=117, y=64):
        for x in range(low, high + 1):
            for z in range(low, high + 1):
                self.blocks[(x, y, z)] = GRASS
                self.blocks[(x, y - 1, z)] = DIRT
        return self

    def tree(self, x, z, *, base=65, height=4, log=OAK):
        for y in range(base, base + height):
            self.blocks[(x, y, z)] = log
        return self

    def wall(self, xs, zs, ys, block=PLANKS):
        for x in xs:
            for z in zs:
                for y in ys:
                    self.blocks[(x, y, z)] = block
        return self

    def pond(self, xs, zs, *, y=64):
        for x in xs:
            for z in zs:
                self.blocks.pop((x, y, z), None)
                self.blocks[(x, y - 1, z)] = SAND
                self.fluids[(x, y, z)] = WATER
        return self

    def ray(self, position, yaw, pitch):
        """``(bloc visé, identifiant, fluide visé, identifiant du fluide)`` depuis l'œil debout (``None`` s'il n'y en a
        pas dans la portée)."""
        eye = (position[0], position[1] + STANDING_EYE, position[2])
        ray = direction(yaw, pitch)
        fluid = None
        for cell, _length in traversed(eye, ray, REACH):
            if fluid is None and cell in self.fluids:
                fluid = cell
            if cell in self.blocks:
                return cell, self.blocks[cell], fluid, self.fluids.get(fluid)
        return None, None, fluid, self.fluids.get(fluid)

    def feet_level(self, column, near):
        """Hauteur des pieds d'un joueur posé dans ``column`` au plus près de ``near`` (sol plein, deux cases libres
        au-dessus), ou ``None``."""
        for feet in sorted(range(near - 3, near + 4), key=lambda level: abs(level - near)):
            x, z = column
            if ((x, feet - 1, z) in self.blocks and (x, feet, z) not in self.blocks
                    and (x, feet + 1, z) not in self.blocks):
                return feet
        return None


def scan_into(world, terrain, fluid_hits, position, yaw, *, step, band, at, number, stop_after=None):
    """Balayage simulé comme ``ScreenControl._scan_area`` : chaque regard du plan est une sonde intégrée à
    ``terrain`` (marche prouvée à la position, puis bloc visé), et le fluide visé lu va dans ``fluid_hits``. Rend
    ``(regards, dernier lacet, dernier tangage, interrompu)`` ; ``stop_after`` : arrêt d'urgence après ce regard."""
    looks, last = 0, (yaw, 0.0)
    for look_yaw, pitch in scan_plan(yaw, step, band):
        if stop_after is not None and looks >= stop_after:
            return looks, last[0], last[1], True
        looks += 1
        last = (look_yaw, pitch)
        terrain.walked(position, at)
        hit, block, fluid, fluid_id = world.ray(position, look_yaw, pitch)
        if hit is not None:
            eye = (position[0], position[1] + STANDING_EYE, position[2])
            terrain.probe(eye, look_yaw, pitch, hit, block, at)
        if fluid is not None:
            fluid_hits[fluid] = {"id": fluid_id, "scan": number}
    return looks, last[0], last[1], False


def scan_duration(looks):
    return looks * LOOK_SECONDS


def heading(start, end):
    """Lacet du jeu de ``start`` vers ``end`` (``(x, z)``)."""
    return math.degrees(math.atan2(-(end[0] - start[0]), end[1] - start[1]))
