"""Récolte d'un arbre de forme quelconque (but ``harvest``, ``shape`` ``tree``, docs/monde-recolter.md « Arbres »).

``TreeRun`` étend ``HarvestRun`` : mêmes visées, mêmes cassages prouvés un par un, même ramassage final. En plus :

- voisins par les côtés, les arêtes et les coins (acacia, branches des grands chênes, troncs 2 × 2) ;
- une feuille ou une liane qui cache un candidat est cassée **si la session le permet** (``breaking.blocks``), et
  seulement quand aucun candidat dégagé ne reste ; tout autre obstacle reste intact ;
- déplacement borné vers une colonne au sol d'où les candidats hors de portée ou cachés deviennent visables.

Aucune espèce d'arbre n'est codée : seuls l'identifiant lu par F3 et la carte du terrain décident. Les bûches qu'aucune
place au sol ne met à portée restent en place et sont rendues (``evidence.tree.too_high``) : aucune montée ici.
"""

from __future__ import annotations

import math

from .block_break import permits
from .collect_drops import in_column
from .engine import WALK_ZONE_MARGIN
from .goals import _Stop
from .harvest import DEFAULT_REACH, MAX_HOLDS, eye_distance, neighbours, refusal_code, screen_candidate, unsafe
from .harvest_run import AIM_TOLERANCE, HarvestRun, ray_crossed
from .navigation import angle_difference
from .route import next_move
from .screen_target import aim_angles, eye_position
from .state import Uncertain
from .terrain import MIN_SEGMENT, traversed

LEAVES_TAG = "minecraft:leaves"
VINES = ("minecraft:vine",)
MAX_STANDS = 12  # places au sol essayées au plus
MAX_STAND_MOVES = 4  # déplacements au plus vers une même place
STAND_RADIUS = 4  # blocs : colonnes essayées autour d'un candidat
STAND_MARGIN = 0.3  # bloc de portée gardé en réserve pour l'arrêt réel dans la colonne
STERILE_CUTS = 12  # feuilles cassées de suite sans nouvelle bûche avant de conclure ; à qualifier
FINAL = ("known_empty", "not_same_block", "not_permitted")  # motifs qu'un déplacement ne change pas


def is_soft(block_id, block_tags=None):
    """Feuille (tag du client, sinon suffixe ``_leaves``) ou liane : seuls obstacles qu'une récolte peut casser."""
    if not isinstance(block_id, str):
        return False
    known = block_tags(block_id, LEAVES_TAG) if callable(block_tags) else None
    return known is True or block_id in VINES or (known is None and block_id.endswith("_leaves"))


class TreeRun(HarvestRun):
    """Phases de ``HarvestRun``, plus ``cut`` (feuille visée, à casser) et ``move`` (marche vers une place)."""

    max_drop_columns = 9

    def __init__(self, goal, env, **options):
        super().__init__(goal, env, **options)
        self.parked = {}  # candidat -> (motif, détails) : non cassable d'ici, à revoir d'ailleurs
        self.tried = {}  # candidat -> places d'où il a été essayé
        self.cuts = []  # obstacles cassés
        self.uncuttable = set()
        self.obstacle = None  # (bloc, identifiant, candidat caché)
        self.cutting = None  # candidat dont l'obstacle est à casser
        self.sterile_cuts = 0
        self.stand = None  # place visée (x, y, z)
        self.stands, self.bad_stands, self.stand_moves = [], set(), 0

    # -- outils -----------------------------------------------------------------------------------------------

    @property
    def _reach(self):
        return getattr(self.env, "break_reach", None) or DEFAULT_REACH

    def _known(self, block):
        terrain = getattr(self.env, "terrain", None)
        cell = None if terrain is None else terrain.get(block)
        return cell.block if cell is not None and cell.state == "solid" and cell.contradictions == 0 else None

    def _screen(self, block, feet):
        return screen_candidate(block, feet, permissions=self.env.breaking,
                                block_tags=getattr(self.env, "block_tags", None), block_id=self.goal.block,
                                terrain=getattr(self.env, "terrain", None), reach=self._reach)

    def _rank(self, block, feet, broken):
        """Bûche déjà lue, puis case au-dessus d'une bûche cassée, puis les autres ; la plus proche de l'œil d'abord."""
        x, y, z = block
        likely = 0 if self._known(block) == self.goal.block else 1 if (x, y - 1, z) in broken else 2
        return likely, round(eye_distance(feet, block), 6), y, block

    def _here(self, feet):
        return math.floor(feet[0]), round(feet[1]), math.floor(feet[2])

    def _park(self, block, feet, reason, **extra):
        self.parked[block] = (reason, extra)
        self.tried.setdefault(block, set()).add(self._here(feet))

    def _requeue(self, block):
        if self.parked.pop(block, None) is not None:
            self.series.frontier.append(block)

    def _following(self, candidate):
        feet = self._feet().position
        after = {candidate, *self.series.broken}
        options = [block for block in (*self.series.frontier, *neighbours(candidate, "tree"))
                   if block not in after and (block in self.series.frontier or block not in self.series.seen)
                   and self._screen(block, feet) is None]
        if len(self.series.broken) + 1 >= self.goal.max_blocks or not options:
            return None
        return min(options, key=lambda block: self._rank(block, feet, after))

    # -- choix et visée ---------------------------------------------------------------------------------------

    def _pick(self, feet):
        series, broken = self.series, set(self.series.broken)
        for block in sorted(series.frontier, key=lambda b: self._rank(b, feet, broken)):
            series.frontier.remove(block)
            why = self._screen(block, feet)
            screen = self._known_screen(block, feet) if why is None else None
            if screen is not None:  # la carte montre déjà l'obstacle : aucune visée perdue
                self._park_hidden(block, feet, screen, self._known(screen))
                continue
            if why is None:
                return block
            if why[0] in FINAL:
                series.close(block, why[0], **why[1])
            else:
                self._park(block, feet, why[0], **why[1])
        return None

    def _known_screen(self, block, feet):
        """Premier bloc plein connu entre l'œil et le centre de ``block``, ou ``None``."""
        if getattr(self.env, "terrain", None) is None:
            return None
        eye, centre = eye_position(feet), tuple(value + 0.5 for value in block)
        length = math.dist(eye, centre)
        ray = tuple((b - a) / length for a, b in zip(eye, centre, strict=True))
        for cell, inside in traversed(eye, ray, length):
            if cell == block:
                return None
            if inside >= MIN_SEGMENT and self._known(cell) is not None:
                return cell
        return None

    def _soft(self, block, seen, feet):
        tags = getattr(self.env, "block_tags", None)
        return (is_soft(seen, tags) and block not in self.uncuttable and unsafe(block, feet) is None
                and permits(self.env.breaking, block, seen, tags)[0])

    def _park_hidden(self, candidate, feet, hit, seen):
        self._park(candidate, feet, "obstructed", by=list(hit), seen=seen, soft=self._soft(hit, seen, feet))
        if seen == self.goal.block:
            self.series.add(hit)  # autre bûche devant : le candidat revient quand elle est cassée

    def _probe(self):
        self._check_stop()
        series, reading = self.series, self._feet()
        feet = reading.position
        if len(series.broken) >= self.goal.max_blocks:
            series.end("max_blocks")
        elif series.probes >= self.goal.max_probes:
            series.end("probes_exhausted")
        elif self.sterile_cuts >= STERILE_CUTS:
            series.end("no_more_seen")
        if series.ended is not None:
            return self._conclude()
        candidate = self._pick(feet)
        self.cutting = None
        if candidate is None:
            hidden = [block for block, (reason, extra) in self.parked.items()
                      if reason == "obstructed" and extra.get("soft") and tuple(extra["by"]) not in self.uncuttable]
            if hidden:
                candidate = min(hidden, key=lambda block: self._rank(block, feet, set(series.broken)))
                del self.parked[candidate]
                self.cutting = candidate
            elif self._choose_stand(feet):
                self.phase = "move"
                return
            else:
                series.end("no_candidate")
                return self._conclude()
        series.probes += 1
        if reading.target is None or tuple(reading.target) != candidate:
            outcome = self._try("target", {"target": list(candidate)})
            reading = self._feet()
            if outcome.status != "confirmed":
                self._hidden(candidate, reading, refusal_code(outcome.reason))
                return
        seen = self._identity(candidate)
        if seen is not None and seen != self.goal.block:
            series.close(candidate, "not_same_block", source="f3", seen=seen)
            return
        self.candidate, self.phase = candidate, "break"

    def _identity(self, block):
        """Identifiant lu du bloc visé s'il est bien ``block`` (lecture réduite, sans entrée), sinon ``None``."""
        look = getattr(self.env, "target_identity", None)
        found = look() if callable(look) else None
        return found[1] if found is not None and tuple(found[0]) == tuple(block) else None

    def _hidden(self, candidate, reading, code):
        """Visée refusée : case vide traversée, obstacle à casser, autre bûche devant, ou candidat mis de côté."""
        feet, series = reading.position, self.series
        hit = None if reading.target is None else tuple(reading.target)
        centred = False
        if reading.yaw is not None and reading.pitch is not None:
            yaw, pitch = aim_angles(feet, candidate, reading.yaw)
            centred = (abs(angle_difference(yaw, reading.yaw)) <= AIM_TOLERANCE
                       and abs(pitch - reading.pitch) <= AIM_TOLERANCE)
        if not centred:
            self._park(candidate, feet, "aim_refused", code=code or None)
            return
        if hit is None or ray_crossed(reading, candidate, hit):
            series.close(candidate, "seen_empty", by=None if hit is None else list(hit))
            return
        seen = self._identity(hit)
        if self.cutting == candidate and self._soft(hit, seen, feet):
            self.obstacle, self.phase = (hit, seen, candidate), "cut"
            return
        self._park_hidden(candidate, feet, hit, seen)

    # -- cassages ---------------------------------------------------------------------------------------------

    def _break(self):
        candidate, count = self.candidate, len(self.series.broken)
        super()._break()
        if len(self.series.broken) > count:
            self.sterile_cuts = 0
            self._freed(candidate)

    def _freed(self, block):
        for hidden in [b for b, (_, extra) in self.parked.items() if extra.get("by") == list(block)]:
            self._requeue(hidden)

    def _cut(self):
        """Casse l'obstacle visé, par le même ``break_block`` prouvé ; un refus le laisse et garde le candidat caché."""
        self._check_stop()
        (hit, seen, candidate), self.obstacle, self.phase = self.obstacle, None, "probe"
        args = {"target": list(hit), "block": seen, **({"collect": True} if self.goal.collect else {})}
        outcome = self._try("break_block", args)
        found = outcome.data.get("break") if isinstance(outcome.data, dict) else None
        if outcome.status == "confirmed" and (found is None or found.get("status") == "broken"):
            self.cuts.append(list(hit))
            self.sterile_cuts += 1
            self.series.frontier.append(candidate)
            self._freed(hit)
            if self.goal.tool and isinstance(found, dict) and found.get("tool_broken") is True:
                self.tool_broken += 1
                if len(self.holds) < MAX_HOLDS:
                    self.after_hold, self.phase = "probe", "hold"
            return
        self.uncuttable.add(hit)
        self._park(candidate, self._feet().position, "obstructed", by=list(hit), seen=seen, soft=False)

    # -- déplacement ------------------------------------------------------------------------------------------

    def _choose_stand(self, feet):
        """Place au sol, à la hauteur des pieds, d'où le plus de candidats mis de côté deviennent visables (bûches déjà
        lues d'abord), à égalité la plus proche. ``False`` s'il n'y en a pas ou si la marche n'est pas offerte."""
        terrain = getattr(self.env, "terrain", None)
        offered = getattr(self.env, "walk_offered", None)
        if terrain is None or not callable(offered) or not offered() or len(self.stands) >= MAX_STANDS:
            return False
        level, scores = round(feet[1]), {}
        for block in self.parked:
            for x in range(block[0] - STAND_RADIUS, block[0] + STAND_RADIUS + 1):
                for z in range(block[2] - STAND_RADIUS, block[2] + STAND_RADIUS + 1):
                    place, centre = (x, level, z), (x + 0.5, float(level), z + 0.5)
                    if (place in self.bad_stands or place in self.tried.get(block, ())
                            or eye_distance(centre, block) > self._reach - STAND_MARGIN
                            or unsafe(block, centre) is not None or not self._inside(centre)
                            or terrain.classify(place) not in ("walkable", "unknown")):
                        continue
                    known, total = scores.get(place, (0, 0))
                    scores[place] = (known + (self._known(block) == self.goal.block), total + 1)
        if not scores:
            return False
        self.stand = min(scores, key=lambda p: (-scores[p][0], -scores[p][1],
                                                math.hypot(p[0] + 0.5 - feet[0], p[2] + 0.5 - feet[2]), p))
        self.stands.append({"column": [self.stand[0], self.stand[2]], "reached": False})
        self.stand_moves = 0
        return True

    def _inside(self, point):
        zone = getattr(self.env.config, "zone", None)
        return zone is None or zone.contains(point, WALK_ZONE_MARGIN)

    def _move(self):
        """Un déplacement borné vers la place choisie ; arrivé, les candidats mis de côté sont essayés de nouveau."""
        self._check_stop()
        feet, place = self._feet().position, self.stand
        if in_column(feet, place):
            self.stands[-1]["reached"] = True
            here = self._here(feet)
            for block in [b for b in self.parked if here not in self.tried.get(b, ())]:
                self._requeue(block)
            self.bad_stands.add(place)  # essayée : jamais choisie deux fois
            self.phase = "probe"
            return
        steps = getattr(self.env, "step_offered", None)
        try:
            if self.stand_moves >= MAX_STAND_MOVES:
                raise Uncertain("place non atteinte")
            name, to = next_move(self.env.terrain, feet, place, contains=self._inside, reach=0.0,
                                 steps=bool(callable(steps) and steps()), arrive=lambda point: in_column(point, place))
        except Uncertain as error:
            return self._give_up(place, str(error))
        self.stand_moves += 1
        try:
            self.act(name, {"to": to})
        except _Stop as stop:
            if stop.status != "blocked" or stop.evidence.get("engine_reason") is None or stop.reason in (
                    "stopped", "focus_lost"):
                raise
            self._give_up(place, stop.evidence["engine_reason"])

    def _give_up(self, place, why):
        self.bad_stands.add(place)
        self.stands[-1]["refused"] = why
        self.phase = "probe"

    # -- fin --------------------------------------------------------------------------------------------------

    def _conclude(self):
        for block, (reason, extra) in self.parked.items():
            self.series.close(block, reason, **extra)
        self.parked = {}
        self.phase = "collect"

    def _drop_columns(self, feet):
        """Colonnes de chute ramenées au niveau du sol du joueur ; une colonne voisine d'une autre déjà retenue est dans
        sa boîte de ramassage : elle n'est pas visitée."""
        level, (bx, _, bz) = round(feet[1]), self.series.lowest()
        kept, skipped = [(bx, bz)], []
        for x, z in sorted({(b[0], b[2]) for b in self.series.broken} - {(bx, bz)},
                           key=lambda c: (-math.hypot(c[0] - bx, c[1] - bz), c)):
            near = any(max(abs(x - a), abs(z - b)) <= 1 for a, b in kept)
            if near or len(kept) >= self.max_drop_columns:
                skipped.append([x, z])
            else:
                kept.append((x, z))
        route, x, z, others = [], feet[0], feet[2], kept[1:]
        while others:
            column = min(others, key=lambda c: (round(math.hypot(x - c[0] - 0.5, z - c[1] - 0.5), 6), c))
            others.remove(column)
            route.append((column[0], level, column[1]))
            x, z = column[0] + 0.5, column[1] + 0.5
        return route, skipped

    def _learn(self, report):
        if self.cuts:  # pousses, bâtons ou pommes mêlés aux bûches : rien à attribuer
            self.learning = {"learned": False, "reason": "obstacles_cut"}
            return
        super()._learn(report)

    def _evidence(self):
        evidence = super()._evidence()
        ground = [self.goal.at[1], *(block[1] for block in self.series.broken)]
        limit = min(ground) + 1.62 + self._reach  # centre le plus haut visable depuis le pied de l'arbre
        left = [entry["block"] for entry in self.series.closed if entry["reason"] == "out_of_reach"]
        left += [list(block) for block, (reason, _) in self.parked.items() if reason == "out_of_reach"]
        evidence["tree"] = {"obstacles_cut": list(self.cuts), "stands": [dict(entry) for entry in self.stands],
                            "logs_left": [b for b in evidence["remaining"] if self._known(b) == self.goal.block],
                            "too_high": [b for b in left if b[1] + 0.5 > limit]}
        return evidence


__all__ = ["TreeRun", "is_soft"]
