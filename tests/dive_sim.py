"""Plongée dans l'eau simulée (tâche A3) : ``WaterWorld`` plus la descente par ``sneak`` et des cartes vues jusqu'au
fond. ``SINK`` suit le code vanilla **de mémoire** (symétrique de la poussée du saut) : **À QUALIFIER**, comme toutes les
constantes de ``water_sim``."""

from minecraftia.water_map import EMPTY_FLUID
from water_sim import STONE, WATER_ID, WaterWorld

SINK = 0.04  # blocs par pas, ajoutés à la chute tant que ``sneak`` est tenue dans l'eau (environ 4,5 blocs/s)


class DiveWorld(WaterWorld):
    """``sink`` : poussée vers le bas ; plus faible, la descente est plus lente (0,0035 : environ 0,85 bloc/s)."""

    def __init__(self, *args, sink=SINK, **options):
        super().__init__(*args, **options)
        self.sink = sink

    def _tick(self):
        if "sneak" in self.keys and self.in_water:
            self.velocity[1] -= self.sink
        super()._tick()

    def maps(self, *, margin=3):
        terrain, fluids = super().maps(margin=margin)
        for x, z in self.water:
            for y in range(self.level - self.depth + 1, self.level - 1):
                cell = (x, y, z)
                if cell in self.blocks:
                    terrain.placed(cell, STONE, 1.0)
                    fluids.observe(cell, EMPTY_FLUID, 1.0)
                else:
                    terrain.cleared(cell, 1.0)
                    fluids.observe(cell, WATER_ID, 1.0)
        return terrain, fluids
