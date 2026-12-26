"""Pêche simulée : images synthétiques (eau, bouchon rouge), horloge et ports de ``fishing.fish_once``."""

import numpy as np

from minecraftia.fishing import FISHING_ROD, Setup

SIZE = 200
CENTER = (100, 100)
WATER_RGB = (40, 80, 160)
RED = (200, 30, 30)
REST = (50, 140)  # coin haut gauche du bouchon au repos, hors du carré du viseur


def image(*blobs, background=WATER_RGB, side=8):
    rgb = np.zeros((SIZE, SIZE, 3), dtype=np.uint8)
    rgb[:] = background
    for x, y in blobs:
        rgb[y:y + side, x:x + side] = RED
    return rgb


def resting(_index):
    return [REST]


def dipping(frames):
    """Bouchon au repos, tiré sous l'eau (plus aucun texel rouge, mesuré en jeu) aux images ``frames``."""
    return lambda index: [] if index in frames else [REST]


class SimPorts:
    def __init__(self, scene=resting, *, setup=None, health=None, aim=None, before=(), dark_at=None, slow_at=None,
                 stuck=False, raise_at=None, error=None):
        self.t = 0.0
        self.scene = scene
        self.first = setup or Setup(True, FISHING_ROD, 20, "minecraft:water", 13)
        self.health_of = health or (lambda _ports: 20)
        self.aim_of = aim or (lambda _ports: ((0.5, 64.0, 0.5), 0.0, 30.0))
        self.before, self.dark_at, self.slow_at, self.stuck = before, dark_at, slow_at, stuck
        self.raise_at, self.error = raise_at, error
        self.presses, self.tilts, self.tilt_ok = [], [], True
        self.index = 0

    def tilt(self, dpitch):
        self.tilts.append(dpitch)
        return self.tilt_ok

    def now(self):
        return self.t

    def check(self):
        if self.raise_at is not None and self.t >= self.raise_at:
            raise self.error

    def pause(self, seconds):
        self.t += seconds

    def setup(self):
        return self.first

    def health(self):
        return self.health_of(self)

    def aim(self):
        return self.aim_of(self)

    def press_use(self):
        self.presses.append(self.t)

    def view(self):
        if not self.presses:
            return image(*self.before), self.t, CENTER, 1
        if len(self.presses) > 1:
            return image(*((REST,) if self.stuck else ())), self.t, CENTER, 1
        index, self.index = self.index, self.index + 1
        if index == self.slow_at:
            self.t += 0.5
        if self.dark_at is not None and index >= self.dark_at:
            return image(background=(5, 8, 16)), self.t, CENTER, 1
        return image(*self.scene(index)), self.t, CENTER, 1
