"""Pilier (docs/monde-recolter.md, « Grands arbres ») : monter d'un bloc en le posant sous soi, redescendre en cassant
ce même bloc. Pur : aucune lecture, aucune entrée ; l'exécution est dans ``runtime/screen_pillar.py``.

Montée : saut et « utiliser » tenus ensemble, regard vers le bas. Le jeu réessaie la pose tous les 4 ticks, et les pieds
restent plus de 4 ticks au-dessus de la case à remplir : une pose a lieu pendant le saut. Le saut est relâché dès le
décollage, donc un seul bloc peut être posé : le suivant exigerait un second saut (la case des pieds est occupée).
"""

import math

from .block_place import is_gravity_block, item_block_refusal

LOOK_DOWN = 88.0  # degrés : sous la butée verticale du regard
CENTRE_TOLERANCE = 0.30  # bloc : écart des pieds au centre de la colonne (arrivée d'une marche)
AIRBORNE = 0.20  # bloc au-dessus du départ : décollage vu, le saut est relâché
APEX = 1.10  # bloc : au-dessus de la case remplie ; l'atterrissage n'est jugé qu'ensuite
REST = 5e-4  # bloc : hauteur entière lue au repos (le passage le plus proche en vol en est à 0,0013)
DRIFT = 0.15  # bloc : glissade horizontale tolérée
UP_SECONDS = 1.5  # s : un saut dure environ 0,6 s ; à qualifier
FALL_SECONDS = 1.5  # s : chute d'un bloc après le cassage ; à qualifier
BLIND_MAX = 0.30  # s sans lecture utilisable


def column(position):
    return math.floor(position[0]), math.floor(position[2])


def stance_refusal(position):
    """``(code, texte)`` si le pilier ne peut pas partir de ``position`` (hauteur non entière, corps trop loin du centre
    de sa colonne), sinon ``None``."""
    x, y, z = position
    if abs(y - round(y)) > REST:
        return "not_on_block", "les pieds ne sont pas à une hauteur entière"
    if max(abs(x - math.floor(x) - 0.5), abs(z - math.floor(z) - 0.5)) > CENTRE_TOLERANCE + 1e-9:
        return "not_centred", "le joueur est trop loin du centre de sa colonne"
    return None


def item_refusal(item, target, permission, block_tags=None):
    """``(code, texte)`` si la session ou la nature de ``item`` interdit de le poser en ``target``, sinon ``None``."""
    if permission is None:
        return "placing_not_permitted", "la session n'autorise aucune pose (clé placing absente)"
    if not permission.permits_item(item, block_tags):
        return "item_not_allowed", "l'objet n'est pas dans placing.blocks"
    code = None if target is None else permission.refusal(target)
    if code is not None:
        return code, "la case n'est pas dans la permission placing"
    if is_gravity_block(item):
        return "gravity_block", "un bloc qui tombe ne porte pas un pilier"
    why = item_block_refusal(item)
    return None if why is None else ("item_unsupported", why)


class RestWatch:
    """Deux lectures distinctes de suite à la hauteur ``level`` exactement : le joueur y repose."""

    def __init__(self, level):
        self.level, self.seen, self.count = level, None, 0

    def step(self, reading):
        if reading.seq == self.seen:
            return False
        self.seen = reading.seq
        self.count = self.count + 1 if abs(reading.position.value[1] - self.level) <= REST else 0
        return self.count >= 2


class UpMonitor:
    """Surveille une montée. ``step`` rend les touches à garder (``jump``, ``use``) ou ``None`` pour finir ;
    ``reason`` : ``landed`` (au repos un bloc plus haut), ``fell_back``, ``moved``, ``unreadable`` ou ``timeout``."""

    def __init__(self, position, now):
        self.start, self.began, self.good_at = position, now, now
        self.peak, self.airborne, self.reason = 0.0, False, None
        self.high, self.low = RestWatch(position[1] + 1), RestWatch(position[1])

    def step(self, reading, now):
        if not reading.usable:
            if now - self.good_at > BLIND_MAX:
                self.reason = "unreadable"
                return None
            return self._keep()
        self.good_at = now
        x, y, z = reading.position.value
        rise = y - self.start[1]
        self.peak = max(self.peak, rise)
        self.airborne = self.airborne or rise >= AIRBORNE
        landed, back = self.high.step(reading), self.low.step(reading)
        if math.hypot(x - self.start[0], z - self.start[2]) > DRIFT:
            self.reason = "moved"
        elif self.peak >= APEX and landed:
            self.reason = "landed"
        elif self.airborne and back:
            self.reason = "fell_back"
        elif now - self.began > UP_SECONDS:
            self.reason = "timeout"
        return None if self.reason is not None else self._keep()

    def _keep(self):
        return {"use"} if self.airborne else {"jump", "use"}


__all__ = ["BLIND_MAX", "FALL_SECONDS", "LOOK_DOWN", "RestWatch", "UP_SECONDS", "UpMonitor", "column",
           "item_refusal", "stance_refusal"]
