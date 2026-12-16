"""Monde simulé pour la visée d'un bloc (E8.5 lot 3) : lancer de rayon de l'œil du joueur contre des blocs pleins, et
caméra qui republie la scène F3 (bloc visé et son type) à chaque impulsion de souris. Simulation seulement."""

import math
from dataclasses import replace

import screen_fixtures as fx

EYE = 1.62
REACH = 20.0  # portée du bloc visé affiché par F3
TYPES = {"chest": "minecraft:chest", "crafting_table": "minecraft:crafting_table", "furnace": "minecraft:furnace",
         "bed": "minecraft:red_bed", "stone": "minecraft:stone"}


def direction(yaw, pitch):
    """Vecteur unitaire du regard (lacet 0 vers +Z, 90 vers -X ; tangage positif vers le bas)."""
    y, p = math.radians(yaw), math.radians(pitch)
    return -math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p)


def ray_hit(position, yaw, pitch, blocks):
    """``(bloc, genre)`` du premier bloc plein touché depuis l'œil, ou ``(None, None)`` (``blocks`` : bloc -> genre)."""
    eye = (position[0], position[1] + EYE, position[2])
    d = direction(yaw, pitch)
    best = None
    for block, kind in blocks.items():
        near, far = 0.0, REACH
        for axis in range(3):
            low, high = block[axis], block[axis] + 1
            if abs(d[axis]) < 1e-12:
                if not low <= eye[axis] <= high:
                    near, far = 1.0, 0.0
                    break
                continue
            t1, t2 = (low - eye[axis]) / d[axis], (high - eye[axis]) / d[axis]
            near, far = max(near, min(t1, t2)), min(far, max(t1, t2))
        if near <= far and (best is None or near < best[0]):
            best = (near, block, kind)
    return (None, None) if best is None else (best[1], best[2])


class TargetCamera:
    """Caméra simulée : applique les mouvements relatifs reçus (``FakeDesktop.on_input``) avec le gain réel ``gain``
    (degrés par count) et publie sur ``source`` la vue de jeu dont F3 donne la position, l'orientation et le bloc visé
    par ``ray_hit``. ``deliver=False`` : l'entrée est perdue. ``position`` peut être changée par le test."""

    def __init__(self, source, spec, blocks, *, gain=(0.135, 0.135), deliver=True):
        self.source, self.spec, self.blocks, self.gain, self.deliver = source, spec, dict(blocks), gain, deliver
        self.yaw, self.pitch, self.position = spec.yaw, spec.pitch, spec.position
        self.moves, self._cache, self.on_move, self.dirty = [], {}, None, False
        self.publish()
        source.on_grab = lambda _source: self.flush()  # la scène n'est rendue qu'à la capture (moins de rendus)

    def __call__(self, event):
        if event[0] != "move":
            return
        self.moves.append(event[1:])
        if self.deliver:
            self.yaw = (self.yaw + event[1] * self.gain[0] + 180.0) % 360.0 - 180.0
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain[1]))
            self.dirty = True
        if self.on_move is not None:
            self.on_move(self)

    def flush(self):
        if self.dirty:
            self.publish()

    def publish(self):
        self.dirty = False
        yaw, pitch = round(self.yaw, 1), round(self.pitch, 1)
        block, kind = ray_hit(self.position, yaw, pitch, self.blocks)
        key = (yaw, pitch, self.position, block)
        if key not in self._cache:
            spec = replace(self.spec, yaw=yaw, pitch=pitch, position=self.position, target=block,
                           target_type=None if kind is None else TYPES[kind],
                           target_props=("facing: east", "type: single") if kind == "chest" else ())
            self._cache[key] = fx.world_scene(spec)
        self.source.show(self._cache[key])
