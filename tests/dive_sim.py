"""Plongée dans l'eau simulée (tâche A3) : ``WaterWorld`` plus la descente par ``sneak`` et des cartes vues jusqu'au
fond. ``SINK`` suit le code vanilla **de mémoire** (symétrique de la poussée du saut) : **À QUALIFIER**, comme toutes
les constantes de ``water_sim``."""

from minecraftia.water_map import EMPTY_FLUID
from water_sim import STONE, WATER_ID, WaterWorld

SINK = 0.04  # blocs par pas, ajoutés à la chute tant que ``sneak`` est tenue dans l'eau (environ 4,5 blocs/s)
LIFT = 0.04  # poussée du saut dans l'eau, déjà appliquée par ``WaterWorld`` (environ 3,5 blocs/s)


class DiveWorld(WaterWorld):
    """``sink`` et ``lift`` : poussées vers le bas et vers le haut. Vitesse établie, en blocs/s : ``100 sink + 0,5`` et
    ``100 lift - 0,5`` (0,015 et 0,025 : les 2 blocs/s que suppose ``DiveLimits``)."""

    def __init__(self, *args, sink=SINK, lift=LIFT, **options):
        super().__init__(*args, **options)
        self.sink, self.lift = sink, lift

    def _tick(self):
        if "sneak" in self.keys and self.in_water:
            self.velocity[1] -= self.sink
        if "jump" in self.keys and self.in_water:
            self.velocity[1] -= LIFT - self.lift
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
