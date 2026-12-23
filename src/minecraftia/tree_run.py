"""Récolte d'un arbre de forme quelconque (but ``harvest``, ``shape`` ``tree``, docs/monde-recolter.md « Arbres »).

``TreeRun`` étend ``HarvestRun`` : mêmes visées, mêmes cassages prouvés un par un, même ramassage final. En plus :

- voisins par les côtés, les arêtes et les coins (acacia, branches des grands chênes, troncs 2 × 2) ;
- une feuille ou une liane qui cache un candidat est cassée **si la session le permet** (``breaking.blocks``), et
  seulement quand aucun candidat dégagé ne reste ; tout autre obstacle reste intact ;
- déplacement borné vers une colonne au sol d'où les candidats hors de portée ou cachés deviennent visables ;
- **pilier** quand des bûches restent trop hautes et que la session permet de les poser (``placing.blocks``) : le joueur
  monte sur les bûches qu'il vient de couper, de préférence à la place du tronc, puis redescend en les recassant.

Aucune espèce d'arbre n'est codée : seuls l'identifiant lu par F3 et la carte du terrain décident. Sans pilier possible,
les bûches trop hautes restent en place et sont rendues (``evidence.tree.too_high``).
"""

from __future__ import annotations

import math

from .block_break import permits
from .collect_drops import in_column
from .engine import MAX_SCAN_CELLS, WALK_ZONE_MARGIN
from .foliage import NEAR_RADIUS, NO_LOG, NO_LOG_RADIUS, rules_out, steps_between
from .goals import _Stop
from .harvest import (
    DEFAULT_REACH,
    MAX_HOLDS,
    REACH_MARGIN,
    block_reach,
    eye_distance,
    neighbours,
    refusal_code,
    screen_candidate,
    unsafe,
)
from .harvest_run import AIM_TOLERANCE, HarvestRun, ray_crossed
from .navigation import angle_difference
from .relief import RISE, GroundLooks, close_by, standing_place
from .screen_target import aim_angles, eye_position
from .state import Uncertain
from .terrain import MIN_SEGMENT, PROBE_RANGE, traversed

LEAVES_TAG = "minecraft:leaves"
VINES = ("minecraft:vine",)
MAX_STANDS = 12  # places au sol essayées au plus
MAX_STAND_MOVES = 4  # déplacements au plus vers une même place
DRY_STANDS = 2  # places sans nouvelle bûche avant de ne plus chercher que les bûches connues ou probables
STAND_RADIUS = 4  # blocs : colonnes essayées autour d'un candidat
STAND_MARGIN = 0.3  # bloc de portée gardé en réserve pour l'arrêt réel dans la colonne
STERILE_CUTS = 12  # feuilles cassées de suite sans nouvelle bûche avant de conclure ; à qualifier
MAX_PILLARS = 6  # piliers au plus par arbre
MAX_PILLAR = 48  # blocs : hauteur d'un pilier
PILLAR_RADIUS = 3  # blocs : colonnes essayées autour d'une bûche trop haute
MAX_LOOKS = 8  # regards par pilier pour savoir si une case trop haute est une bûche
SURVEY_BATCH = 48  # cases regardées au plus par balayage avant de reprendre la coupe
SCOUT_HEIGHT = 12  # cases au plus regardées au-dessus d'une bûche haute, pour trouver le sommet du tronc
ENTRY_SCOUT = 7  # première bûche hors de portée depuis le pied du tronc : regards vers le sommet avant d'y entrer
BLIND_RISE = 2  # pas montés d'affilée vers une bûche dont le dessus n'est pas connu
LEAF_DELAY = 0.4  # s : mise à jour des distances des feuilles (un pas par tick, 7 au plus) après une coupe
TRAIL_STEP = 0.5  # bloc : pas entre deux points du chemin parcouru
MAX_SLIPS = 2  # pas de pilier sans effet (prouvé) tolérés de suite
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
    turn_held = True  # accord du joueur, 2026-12-19 : bûches de l'arbre déjà lues seulement (``_held_turn``)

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
        self.dry_stands = 0  # places choisies depuis la dernière bûche coupée
        self.stands, self.bad_stands, self.stand_moves = [], set(), 0
        self.pillars, self.pillar, self.own = [], [], set()  # bilans ; cases encore posées ; toutes les cases posées
        self.pillar_stand, self.bad_pillars, self.climbing = None, set(), False
        self.looking, self.looked, self.looks, self.suspected = None, set(), 0, set()
        self.surveying, self.surveyed, self.survey_off = [], set(), False
        self.changed = 0.0  # instant du dernier changement de bûches (coupe, pose) : les distances des feuilles suivent
        self.capped, self.slips, self.clear, self.in_hand = None, 0, set(), None
        self.ground = GroundLooks()  # regards vers le sol quand un trajet est refusé (pente, trou)
        self.entry, self.rising = None, 0  # entrée dans la colonne du tronc ; pas montés depuis la dernière coupe

        self.trail, self.broken_at = [], []  # passages ``(heure, (x, z), pieds)`` ; heure de chaque bûche coupée

    def _feet(self):
        reading = super()._feet()
        (x, y, z), now = reading.position, self.env.now()
        if self.trail:
            before, (px, pz), feet = self.trail[-1]
            steps = math.ceil(math.hypot(x - px, z - pz) / TRAIL_STEP)
            self.trail += [(before, (px + (x - px) * i / steps, pz + (z - pz) * i / steps), max(y, feet))
                           for i in range(1, steps)]
        self.trail.append((now, (x, z), y))
        return reading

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
                                terrain=getattr(self.env, "terrain", None), reach=self._reach, overhead=self.climbing)

    def _danger(self, block, feet):
        why = unsafe(block, feet)
        above = self.climbing and why == "unsafe_overhead" and block[1] >= math.floor(feet[1]) + 2
        return None if above else why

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
        if self._entering({candidate, *self.series.broken}):
            return None  # le pas suivant n'est pas une coupe
        feet = self._feet().position
        after = {candidate, *self.series.broken}
        options = [block for block in (*self.series.frontier, *neighbours(candidate, "tree"))
                   if block not in after | self.own
                   and (block in self.series.frontier or block not in self.series.seen)
                   and self._screen(block, feet) is None]
        if len(self.series.broken) + 1 >= self.goal.max_blocks or not options:
            return None
        return min(options, key=lambda block: self._rank(block, feet, after))

    # -- choix et visée ---------------------------------------------------------------------------------------

    def _empty(self, block):
        cell = self.env.terrain.get(block) if getattr(self.env, "terrain", None) is not None else None
        return cell is not None and cell.state == "empty" and cell.contradictions == 0

    def _no_leaf(self, block):
        """Vrai sauf si ``block`` est une feuille lue : une case inconnue peut être vide, elle ne relie rien."""
        return not is_soft(self._known(block), getattr(self.env, "block_tags", None))

    def _floor(self, x, z, feet):
        """Place où se tenir dans la colonne, à la hauteur connue du sol (pente), sinon à celle des pieds."""
        tags = getattr(self.env, "block_tags", None)
        return standing_place(self.env.terrain, x, z, round(feet[1]),
                              avoid=lambda name: name == self.goal.block or is_soft(name, tags))

    def _ray_covers(self, block, feet, unknown):
        """Nombre de cases ``unknown`` qu'un regard vers ``block`` ferait connaître s'il ne rencontre rien."""
        eye, centre = eye_position(feet), tuple(value + 0.5 for value in block)
        length, count = math.dist(eye, centre), 0
        ray = tuple((b - a) / length for a, b in zip(eye, centre, strict=True))
        for cell, inside in traversed(eye, ray, PROBE_RANGE):
            if self._known(cell) is not None:
                break
            count += inside >= MIN_SEGMENT and cell in unknown
        return count

    def _pick(self, feet):
        series, broken = self.series, set(self.series.broken)
        unknown = {b for b in (*series.frontier, *self.parked) if not self._empty(b) and self._known(b) is None}
        cover = {b: self._ray_covers(b, feet, unknown) for b in series.frontier if b in unknown}

        def order(block):  # bûches sûres ou probables d'abord, puis le regard qui renseigne le plus de cases
            likely, *rest = self._rank(block, feet, broken)
            return likely, -cover.get(block, 0) if likely == 2 else 0, rest
        for block in sorted(series.frontier, key=order):
            series.frontier.remove(block)
            if block in self.own:  # bloc du pilier : seul ``pillar_down`` le casse
                continue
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
        return (is_soft(seen, tags) and block not in self.uncuttable and self._danger(block, feet) is None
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
        if series.ended is not None:
            if self.climbing:
                self.phase = "descend"
                return
            return self._conclude()
        # une absence déduite d'une feuille ne tient pas devant une bûche lue ensuite
        series.reopen("no_log_near", lambda block: self._known(block) == self.goal.block)
        for block in [b for b in self.parked if self._here(feet) not in self.tried.get(b, ())] if self.climbing else ():
            self._requeue(block)  # nouvelle hauteur
        if self._enter_trunk(feet):
            return
        if self._survey_due(feet):
            self.phase = "survey"
            return
        candidate = self._pick(feet)
        self.cutting = None
        if candidate is None:
            hidden = [block for block, (reason, extra) in self.parked.items()
                      if reason == "obstructed" and extra.get("soft") and tuple(extra["by"]) not in self.uncuttable]
            sterile = self.sterile_cuts >= STERILE_CUTS
            if hidden and self._reread_leaves(hidden, feet):
                self.phase = "survey"
                return
            hidden = self._worth_cutting(hidden)
            if hidden and not sterile:
                candidate = min(hidden, key=lambda block: self._rank(block, feet, set(series.broken)))
                del self.parked[candidate]
                self.cutting = candidate
            elif self._elsewhere(feet, sterile):
                return
            else:
                series.end("no_more_seen" if sterile else "no_candidate")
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

    # -- entrée dans le tronc ---------------------------------------------------------------------------------

    def _entering(self, broken):
        """Place (pied du tronc) à rejoindre dès que les deux bûches du bas sont coupées et que le tronc continue : les
        bûches suivantes tombent alors sur le joueur, et un pilier éventuel part de là. Une fois par arbre, si le
        pilier est offert ; sinon ``None``."""
        x, y, z = self.goal.at
        offered, walk = getattr(self.env, "pillar_offered", None), getattr(self.env, "walk_offered", None)
        if (self.entry == "done" or self.climbing or getattr(self.env, "terrain", None) is None
                or not {(x, y, z), (x, y + 1, z)} <= set(broken) or self._empty((x, y + 2, z))
                or not callable(offered) or not offered(self.goal.block) or not callable(walk) or not walk()
                or not self._inside((x + 0.5, float(y), z + 0.5))):
            return None
        return x, y, z

    def _enter_trunk(self, feet):
        place = self._entering(self.series.broken)
        if place is None or abs(place[1] - round(feet[1])) > RISE:
            return False
        x, y, z = place
        if self.entry is None and self._survey_offered():
            self.entry = "looked"
            # sol et passage derrière le tronc (marche debout si tout est praticable), et sommet du tronc
            ux, uz = x + 0.5 - feet[0], z + 0.5 - feet[2]
            bx, bz = (x + (1 if ux > 0 else -1), z) if abs(ux) >= abs(uz) else (x, z + (1 if uz > 0 else -1))
            cells = [(x, y - 1, z), (bx, y - 1, bz), (bx, y, bz), (bx, y + 1, bz),
                     *((x, y + up, z) for up in range(ENTRY_SCOUT, ENTRY_SCOUT + 4))]
            self.surveying = [b for b in cells if self._known(b) is None and not self._empty(b)]
            if self.surveying:
                self.phase = "survey"
                return True
        self.entry = "done"
        self.stand = self.pillar_stand = place
        self.stands.append({"column": [x, z], "reached": False, "pillar": True})
        self.stand_moves, self.phase = 0, "move"
        return True

    # -- balayage du regard -----------------------------------------------------------------------------------

    def _survey_offered(self):
        offered = getattr(self.env, "scan_offered", None)
        return (not self.survey_off and getattr(self.env, "terrain", None) is not None and callable(offered)
                and bool(offered()))

    def _ruled_out(self, block):
        """Vrai si une feuille déjà lue montre qu'aucune bûche ne peut être en ``block`` (``foliage.rules_out``).
        Suite du tronc (au-dessus d'une bûche coupée) : preuve exacte seulement. Essai du 2026-12-19 : le sommet d'un
        sapin, écarté par la distance d'une feuille, restait en place sans être signalé."""
        read = getattr(self.env, "leaf_distance", None)
        if not callable(read):
            return False
        x, y, z = block
        radius = NEAR_RADIUS if (x, y - 1, z) in self.series.broken else NO_LOG_RADIUS
        for dx in range(-4, 5):
            for dy in range(-4 + abs(dx), 5 - abs(dx)):
                rest = 4 - abs(dx) - abs(dy)
                for dz in range(-rest, rest + 1):
                    leaf = (x + dx, y + dy, z + dz)
                    found = read(leaf)
                    if found is not None and rules_out(found[0], leaf, block, self._no_leaf, radius=radius):
                        return True
        return False

    def _unknown(self, feet):
        """Cases dont on ignore si elles sont des bûches, à portée de vue de F3 : candidats, cases trop hautes, et
        cases au-dessus des bûches hautes déjà lues (sommet du tronc)."""
        here, (x, y, z) = self._here(feet), self._here(feet)
        cells = [*self.series.frontier,
                 *(b for b, (reason, _) in self.parked.items() if reason in ("out_of_reach", "unsafe_overhead"))]
        for high in [b for b, (reason, _) in self.parked.items()
                     if reason in ("out_of_reach", "unsafe_overhead") and self._known(b) == self.goal.block]:
            for up in range(1, SCOUT_HEIGHT + 1):
                above = (high[0], high[1] + up, high[2])
                known = self._known(above)
                if known is None and not self._empty(above):
                    cells.append(above)
                if known != self.goal.block:
                    break
        return [b for b in dict.fromkeys(cells)
                if self._known(b) is None and not self._empty(b) and b not in self.own
                and (b, here) not in self.surveyed and b not in ((x, y, z), (x, y + 1, z))
                and self._danger(b, feet) != "unsafe_support" and eye_distance(feet, b) < PROBE_RANGE - 1
                and permits(self.env.breaking, b, self.goal.block, getattr(self.env, "block_tags", None))[0]]

    def _survey_due(self, feet):
        """Balayer les cases inconnues plutôt que de les viser une par une, quand aucune bûche connue ou probable
        (au-dessus d'une bûche coupée) n'est à couper d'ici."""
        if not self._survey_offered() or not self.series.broken and self.goal.at in self.series.frontier:
            return False  # première bûche : donnée par le but, elle est visée directement
        broken = set(self.series.broken)
        for block in self.series.frontier:
            likely = self._known(block) == self.goal.block or (block[0], block[1] - 1, block[2]) in broken
            if likely and block not in self.own and self._screen(block, feet) is None \
                    and self._known_screen(block, feet) is None:
                return False
        for block in [b for b in (*self.series.frontier, *self.parked) if self._known(b) is None]:
            if not self._empty(block) and self._ruled_out(block):
                self.parked.pop(block, None)
                if block in self.series.frontier:
                    self.series.frontier.remove(block)
                self.series.close(block, "no_log_near", source="leaf_distance")
        cells = sorted(self._unknown(feet), key=lambda b: self._rank(b, feet, broken))
        self.surveying = cells[:SURVEY_BATCH]
        return bool(self.surveying)

    def _survey(self):
        """Un balayage (``scan_area`` avec ``targets``) : une rotation et une lecture réduite par case, sans clic."""
        self._check_stop()
        feet, cells = self._feet().position, self.surveying
        self.surveying, self.phase = [], "probe"
        outcome = self._try("scan_area", {"targets": [list(block) for block in cells[:MAX_SCAN_CELLS]]})
        if outcome.status != "confirmed":
            self.survey_off = True  # visées une par une, comme sans cette capacité
            return
        here, broken = self._here(feet), set(self.series.broken)
        for block in cells:
            self.surveyed.add((block, here))
            self.looked.add(block)
            if self._known(block) == self.goal.block:
                self.series.add(block)
            elif (self._known(block) is None and not self._empty(block)
                  and ((block[0], block[1] - 1, block[2]) in broken or self._announced(block, feet))):
                self.suspected.add(block)  # suite possible du tronc ou d'une branche, cachée par une feuille

    def _explained(self, leaf, distance, logs):
        return any(steps_between(leaf, log) <= distance for log in logs)

    def _announced(self, block, feet):
        """Vrai si la feuille qui cache ``block`` annonce une bûche qu'aucune bûche connue n'explique, et que
        ``block`` peut être celle-là. Distance lue trop tôt après une coupe : les bûches coupées l'expliquent aussi."""
        read, leaf = getattr(self.env, "leaf_distance", None), self._known_screen(block, feet)
        found = read(leaf) if callable(read) and leaf is not None else None
        if found is None or found[0] >= NO_LOG or steps_between(leaf, block) > found[0] or self._ruled_out(block):
            return False
        logs = self._logs() + (self.series.broken if found[1] < self.changed + LEAF_DELAY else [])
        return not self._explained(leaf, found[0], logs)

    def _logs(self):
        """Bûches lues et encore en place, pilier compris."""
        return [b for b in (*self.parked, *self.series.frontier) if self._known(b) == self.goal.block] + self.pillar

    def _reread_leaves(self, hidden, feet):
        """Relit, une fois par changement, les feuilles qui cachent un candidat : leur distance décide de les couper."""
        read = getattr(self.env, "leaf_distance", None)
        if not self._survey_offered() or not callable(read):
            return False
        leaves = {tuple(self.parked[b][1]["by"]) for b in hidden if self._known(b) is None}
        key = (self.changed, self._here(feet))
        old = [leaf for leaf in leaves if (leaf, key) not in self.surveyed
               and ((found := read(leaf)) is None or found[1] < self.changed + LEAF_DELAY)]
        self.surveyed.update((leaf, key) for leaf in old)
        self.surveying = sorted(old, key=lambda b: (eye_distance(feet, b), b))[:SURVEY_BATCH]
        if self.surveying:
            wait = self.changed + LEAF_DELAY - self.env.now()
            if wait > 0:
                self.env.wait(min(wait, LEAF_DELAY))  # le jeu met à jour les distances de proche en proche
        return bool(self.surveying)

    def _worth_cutting(self, hidden):
        """Candidats cachés dont la feuille mérite d'être coupée : une bûche connue, ou une feuille dont la distance
        annonce une bûche qu'aucune bûche connue n'explique. Feuille sans distance lue : coupée comme avant."""
        read = getattr(self.env, "leaf_distance", None)
        if not callable(read):
            return hidden
        logs, kept = self._logs(), []
        for block in hidden:
            leaf = tuple(self.parked[block][1]["by"])
            found = read(leaf)
            if self._known(block) == self.goal.block or block in self.suspected or found is None:
                kept.append(block)
            elif self._ruled_out(block) or found[0] >= NO_LOG:
                del self.parked[block]
                self.series.close(block, "no_log_near", source="leaf_distance")
            elif not self._explained(leaf, found[0], logs):
                kept.append(block)
        return kept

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
            self._identity(candidate)  # la carte apprend toutes les cases traversées
            series.close(candidate, "seen_empty", by=None if hit is None else list(hit))
            return
        seen = self._identity(hit)
        if self.cutting == candidate and self._soft(hit, seen, feet):
            self.obstacle, self.phase = (hit, seen, candidate), "cut"
            return
        self._park_hidden(candidate, feet, hit, seen)

    # -- cassages ---------------------------------------------------------------------------------------------

    def _rearm(self):
        """Reprend l'outil après une pose ; ``True`` si c'était le pas de ce tour."""
        if self.in_hand is None:
            return False
        self.in_hand = None
        if not self.goal.tool:
            return False
        self._try("hold_item", {"for_block": self.goal.block})  # refus : on casse avec ce qui est tenu
        return True

    def _break(self):
        self._check_stop()
        if self._rearm():
            return
        candidate, count = self.candidate, len(self.series.broken)
        super()._break()
        if len(self.series.broken) > count:
            self.sterile_cuts = self.looks = self.rising = self.dry_stands = 0
            self.changed = self.env.now()
            self.broken_at.append(self.changed)
            if self.capped == "no_blocks":  # la bûche coupée permet de monter encore
                self.capped, self.slips = None, 0
            self._freed(candidate)

    def _freed(self, block):
        for hidden in [b for b, (_, extra) in self.parked.items() if extra.get("by") == list(block)]:
            self._requeue(hidden)
            self.surveyed = {entry for entry in self.surveyed if entry[0] != hidden}

    def _cut(self):
        """Casse l'obstacle visé, par le même ``break_block`` prouvé ; un refus le laisse et garde le candidat caché."""
        self._check_stop()
        (hit, seen, candidate), self.obstacle, self.phase = self.obstacle, None, "probe"
        args = {"target": list(hit), "block": seen, **({"collect": True} if self.goal.collect else {})}
        outcome = self._try("break_block", args)
        found = outcome.data.get("break") if isinstance(outcome.data, dict) else None
        if outcome.status == "confirmed" and (found is None or found.get("status") == "broken"):
            self.cuts.append(list(hit))
            if candidate is not None:
                self.sterile_cuts += 1
                self.series.frontier.append(candidate)
            self._freed(hit)
            if self.goal.tool and isinstance(found, dict) and found.get("tool_broken") is True:
                self.tool_broken += 1
                if len(self.holds) < MAX_HOLDS:
                    self.after_hold, self.phase = "probe", "hold"
            return
        self.uncuttable.add(hit)
        if candidate is None:
            self.capped = "overhead"
            return
        self._park(candidate, self._feet().position, "obstructed", by=list(hit), seen=seen, soft=False)

    # -- déplacement ------------------------------------------------------------------------------------------

    def _choose_stand(self, feet):
        """Place au sol d'où le plus de candidats mis de côté deviennent visables : bûches déjà lues d'abord, puis suite
        probable du bois, puis le plus de cases vues par bloc marché. Une place d'où la carte montre un candidat masqué
        vaut moins ; une case quelconque masquée ne vaut rien. Après ``DRY_STANDS`` places sans nouvelle bûche, on ne
        marche plus pour des cases quelconques. ``False`` s'il n'y en a pas ou si la marche n'est pas offerte."""
        terrain = getattr(self.env, "terrain", None)
        offered = getattr(self.env, "walk_offered", None)
        if terrain is None or not callable(offered) or not offered() or len(self.stands) >= MAX_STANDS:
            return False
        scores, floors = {}, {}
        dry = self.series.broken and self.dry_stands >= DRY_STANDS
        for block in self.parked:
            known = self._known(block) == self.goal.block or block == self.goal.at
            likely = not known and self._suspect(block)
            if dry and not known and not likely:
                continue
            for x in range(block[0] - STAND_RADIUS, block[0] + STAND_RADIUS + 1):
                for z in range(block[2] - STAND_RADIUS, block[2] + STAND_RADIUS + 1):
                    place = floors[(x, z)] if (x, z) in floors else floors.setdefault((x, z), self._floor(x, z, feet))
                    if place is None:
                        continue
                    centre = (x + 0.5, float(place[1]), z + 0.5)
                    if (place in self.bad_stands or place in self.tried.get(block, ())
                            or block_reach(centre, block) > self._reach - STAND_MARGIN
                            or unsafe(block, centre) is not None or not self._inside(centre)):
                        continue
                    seen = self._known_screen(block, centre) is None
                    if seen or known or likely:
                        above = block[0], block[1] + 1, block[2]  # suite probable : la couper d'ici évite une marche
                        worth = 1 + seen + (block_reach(centre, above) <= self._reach - STAND_MARGIN)
                        a, b, total = scores.get(place, (0, 0, 0))
                        scores[place] = (a + known * worth, b + likely * worth, total + seen)
        if not scores:
            return False
        self.stand = min(scores, key=lambda p: (
            -scores[p][0], -scores[p][1],
            -scores[p][2] / (1.0 + math.hypot(p[0] + 0.5 - feet[0], p[2] + 0.5 - feet[2])), p))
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
            self.dry_stands += 1
            here = self._here(feet)
            for block in [b for b in self.parked if here not in self.tried.get(b, ())]:
                self._requeue(block)
            self.bad_stands.add(place)  # essayée : jamais choisie deux fois
            if place == self.pillar_stand:
                self._start_pillar(place)
            self.phase = "probe"
            return
        steps = getattr(self.env, "step_offered", None)
        try:
            if self.stand_moves >= MAX_STAND_MOVES:
                raise Uncertain("place non atteinte")
            move = self.trip.next(feet, place, contains=close_by(feet, place, self._inside), reach=0.0,
                                  steps=bool(callable(steps) and steps()), arrive=lambda point: in_column(point, place))
            if move is None:  # regard ou entrée dans l'eau (bornés par ``Crossing``) : la marche repart de l'autre rive
                self.stand_moves = 0
                return
            name, to = move
        except Uncertain as error:
            return self._look_down(feet, place) or self._give_up(place, str(error))
        self.stand_moves += 1
        try:
            self.act(name, {"to": to})
        except _Stop as stop:
            if stop.status != "blocked" or stop.evidence.get("engine_reason") is None or stop.reason in (
                    "stopped", "focus_lost"):
                raise
            self._look_down(self._feet().position, place) or self._give_up(place, stop.evidence["engine_reason"])

    def _look_down(self, feet, place):
        """Trajet refusé : regarder le sol inconnu jusqu'à la place, puis réessayer ; ``False`` s'il n'y a plus rien à
        apprendre ou si la place n'est pas au niveau du sol."""
        if not self._survey_offered() or self.env.terrain.classify(place) in ("blocked", "hole", "hazard"):
            return False
        cells = self.ground.cells(self.env.terrain, feet, place)
        return bool(cells) and self._try("scan_area", {"targets": [list(cell) for cell in cells]}).status == "confirmed"

    def _give_up(self, place, why):
        self.bad_stands.add(place)
        self.stands[-1]["refused"] = why
        if place == self.pillar_stand:
            self.bad_pillars.add(place)
            self.pillar_stand = None
        self.phase = "probe"

    # -- pilier -----------------------------------------------------------------------------------------------

    def _elsewhere(self, feet, sterile=False):
        """Plus rien à casser d'ici : monter ou redescendre, changer de place, ou bâtir un pilier ; ``False`` : fini."""
        if self.climbing:
            higher = (self.capped is None and len(self.pillar) < MAX_PILLAR
                      and self._inside((feet[0], feet[1] + 1, feet[2])) and self._too_high(feet))
            if self.looking is None:
                self.phase = "climb" if higher else "descend"
            return True
        if not sterile and self._choose_stand(feet):
            self.phase = "move"
            return True
        return self._choose_pillar(feet)

    def _too_high(self, feet):
        """Bûches lues (ou probables : regard arrêté par une feuille) hors de portée vers le haut. Aucune connue : un
        regard de plus est demandé (phase ``look``), borné."""
        eye = eye_position(feet)
        high = [block for block, (reason, _) in self.parked.items()
                if reason in ("out_of_reach", "unsafe_overhead") and not self._empty(block) and block[1] + 0.5 > eye[1]
                and (not self.climbing or self._beside(feet, block))]
        found = [block for block in high if self._known(block) == self.goal.block or self._suspect(block)]
        unknown = [block for block in high if block not in self.looked and self._known(block) is None]
        if found or not unknown or self.looks >= MAX_LOOKS:
            return found
        broken = set(self.series.broken)
        self.looking = min(unknown, key=lambda b: ((b[0], b[1] - 1, b[2]) not in broken, b[1],
                                                  eye_distance(feet, b), b))
        self.phase = "look"
        return []

    def _suspect(self, block):
        """Suite possible du tronc ou d'une branche, cachée par une feuille ; vaut aussi pour une case regardée avant la
        coupe de la bûche du dessous."""
        return block in self.suspected or (
            block in self.looked and (block[0], block[1] - 1, block[2]) in self.series.broken
            and self._known(block) is None and not self._empty(block) and not self._ruled_out(block))

    def _beside(self, centre, block):
        return math.hypot(block[0] + 0.5 - centre[0], block[2] + 0.5 - centre[2]) <= self._reach - 2 * STAND_MARGIN

    def _look(self):
        """Un regard vers une case trop haute pour savoir si c'est une bûche ; rien n'est cassé."""
        self._check_stop()
        block, self.looking, self.phase = self.looking, None, "probe"
        self.looked.add(block)
        self.looks += 1
        self._try("inspect_block", {"target": list(block)})  # refus sans bloc visé : le ciel est une réponse
        look = getattr(self.env, "target_identity", None)
        found = look() if callable(look) else None
        seen, terrain = self._known(block), self.env.terrain
        cell = terrain.get(block)
        if seen is not None and seen != self.goal.block:
            del self.parked[block]
            self.series.close(block, "not_same_block", source="f3", seen=seen)
        elif cell is not None and cell.state == "empty":
            del self.parked[block]
            self.series.close(block, "known_empty", source="terrain")
        elif found is not None and tuple(found[0]) != block:
            if found[1] == self.goal.block:
                self.series.add(found[0])
            elif (block[0], block[1] - 1, block[2]) in self.series.broken:
                self.suspected.add(block)  # suite possible du tronc, cachée par une feuille

    def _choose_pillar(self, feet):
        """Colonne au sol d'où un pilier mettrait le plus de bûches trop hautes à portée : d'abord à la place du tronc
        coupé (rien n'y gêne la montée et les bûches coupées y tombent sur le joueur)."""
        offered, terrain = getattr(self.env, "pillar_offered", None), getattr(self.env, "terrain", None)
        walk = getattr(self.env, "walk_offered", None)
        if (terrain is None or not callable(offered) or not offered(self.goal.block) or not self.series.broken
                or not callable(walk) or not walk() or len(self.pillars) >= MAX_PILLARS):
            return False
        wanted = self._too_high(feet)
        if self.looking is not None:
            return True
        trunk = {(b[0], b[2]) for b in self.series.broken}
        columns = trunk | {(b[0] + dx, b[2] + dz) for b in wanted for dx in range(-PILLAR_RADIUS, PILLAR_RADIUS + 1)
                           for dz in range(-PILLAR_RADIUS, PILLAR_RADIUS + 1)}
        scores = {}
        for x, z in columns:
            place = self._floor(x, z, feet)
            if place is None:
                continue
            centre = (x + 0.5, float(place[1]), z + 0.5)
            count = sum(self._beside(centre, block) for block in wanted)
            if count and place not in self.bad_pillars and self._inside(centre):
                scores[place] = (-count, (x, z) not in trunk, sum(math.hypot(b[0] - x, b[2] - z) for b in wanted),
                                 math.hypot(centre[0] - feet[0], centre[2] - feet[2]), place)
        if not scores:
            return False
        self.stand = self.pillar_stand = min(scores, key=scores.get)
        self.stands.append({"column": [self.stand[0], self.stand[2]], "reached": False, "pillar": True})
        self.stand_moves, self.phase = 0, "move"
        return True

    def _start_pillar(self, place):
        self.climbing, self.capped, self.slips, self.looks = True, None, 0, 0
        # vues du pied du pilier, sans feuille de côté
        self.looked -= {block for block in self.looked if self._suspect(block)}
        self.suspected = set()
        self.pillars.append({"column": [place[0], place[2]], "height": 0, "logs_before": len(self.series.broken)})

    def _climb(self):
        """Un pas de montée : dégager la case au-dessus de la tête, tenir une bûche, ou sauter et la poser."""
        self._check_stop()
        feet, item = self._feet().position, self.goal.block
        x, y, z = self._here(feet)
        over, cell = (x, y + 2, z), self.env.terrain.get((x, y + 2, z))
        if over not in self.clear and (cell is None or cell.state != "empty"):
            return self._overhead(over, feet)
        if self.in_hand != item:
            if self._try("hold_item", {"item": item}).status != "confirmed":
                self.capped, self.phase = "no_blocks", "probe"
                return
            self.in_hand = item
            return
        outcome = self._try("pillar_up", {"item": item})
        if outcome.status == "confirmed":
            self.slips, self.rising = 0, self.rising + 1
            self.phase = "climb" if self._straight_up((x, y + 1, z)) else "probe"
            self.pillar.append((x, y, z))
            self.own.add((x, y, z))
            self.changed = self.env.now()
            self.pillars[-1]["height"] = max(self.pillars[-1]["height"], len(self.pillar))
            return
        code, self.slips = refusal_code(outcome.reason), self.slips + 1
        if code == "item_not_held" and self.slips < MAX_SLIPS:  # pile épuisée : une autre, s'il en reste
            self.in_hand = None
        elif code != "place_absent" or self.slips >= MAX_SLIPS:
            self.capped, self.phase = code or "refused", "probe"

    def _straight_up(self, here):
        """Monter encore avant de couper : une bûche connue reste hors de portée d'ici, et rien ne gêne (un seul
        changement d'objet, et pas un bloc de plus que nécessaire)."""
        x, y, z = here
        feet = (x + 0.5, float(y), z + 0.5)
        if (len(self.pillar) + 1 >= MAX_PILLAR or not self._empty((x, y + 2, z))
                or not self._inside((x + 0.5, y + 1.0, z + 0.5))):
            return False
        tall = [b for b in self._tall() if b[1] > y + 2 and self._beside(feet, b)]
        if any(block_reach(feet, b) > self._reach for b in tall):
            return True
        own = max((b[1] for b in tall if (b[0], b[2]) == (x, z)), default=None)
        return own is not None and self.rising < BLIND_RISE + self._wide(x, z) and not self._empty((x, own + 1, z)) \
            and self._known((x, own + 1, z)) is None  # tronc plein dont le sommet est caché : il continue souvent

    def _wide(self, x, z):
        """Vrai pour un tronc 2 x 2 : toujours haut, une montée de plus avant de reprendre l'outil."""
        return len({(b[0], b[2]) for b in self.series.broken if max(abs(b[0] - x), abs(b[2] - z)) <= 1}) >= 4

    def _tall(self):
        """Bûches trop hautes déjà lues, et celles lues au-dessus d'elles dans la même colonne."""
        found = []
        for block in [b for b in self.parked if self._known(b) == self.goal.block]:
            while self._known(block) == self.goal.block:
                found.append(block)
                block = (block[0], block[1] + 1, block[2])
        return found

    def _overhead(self, over, feet):
        """Case au-dessus de la tête, inconnue ou pleine : la viser, puis la casser (bûche, feuille) ou s'arrêter."""
        outcome = self._try("target", {"target": list(over)})
        seen = self._identity(over)
        self.phase = "probe"
        if outcome.status != "confirmed":
            if seen is None:  # regard passé au travers
                self.clear.add(over)
                self.phase = "climb"
            else:
                self.capped = "overhead"
        elif seen == self.goal.block or self._soft(over, seen, feet):
            if seen == self.goal.block and over not in self.series.broken:
                self.parked.pop(over, None)
                if over in self.series.frontier:
                    self.series.frontier.remove(over)
                self.series.seen.add(over)
                self.candidate, self.phase = over, "break"
            else:
                self.obstacle, self.phase = (over, seen, None), "cut"
        else:
            self.capped = "overhead"

    def _descend(self):
        """Un pas de descente : reprendre l'outil, ou casser le bloc du pilier sous les pieds."""
        self._check_stop()
        entry = self.pillars[-1]
        if not self.pillar:
            stand, self.pillar_stand, self.climbing, self.phase = self.pillar_stand, None, False, "probe"
            entry["logs"] = len(self.series.broken) - entry.pop("logs_before")
            if self.capped is not None:
                entry["stopped_by"] = self.capped
            built = entry["height"] or not entry["logs"]  # entrée dans le tronc sans monter : il peut encore servir
            if built and (not entry["logs"] or self.capped != "no_blocks"):  # sinon, revenir avec plus de blocs
                self.bad_pillars.add(stand)
            return
        if self._rearm():
            return
        outcome = self._try("pillar_down", {})
        if outcome.status == "confirmed":
            self.slips = 0
            self.pillar.pop()
            self.changed = self.env.now()
            return
        self.slips += 1
        if self.slips > MAX_SLIPS:
            raise _Stop("blocked", "pillar_stuck", engine_reason=outcome.reason)

    # -- fin --------------------------------------------------------------------------------------------------

    def _conclude(self):
        for block, (reason, extra) in self.parked.items():
            if self._empty(block):
                reason, extra = "known_empty", {"source": "terrain"}
            self.series.close(block, reason, **extra)
        self.parked = {}
        self.phase = "collect"

    def _drop_columns(self, feet):
        """Colonnes de chute ramenées au niveau du sol du joueur ; une colonne voisine d'une autre déjà retenue est dans
        sa boîte de ramassage : elle n'est pas visitée."""
        if self._expected() is not None:  # la carte des chutes choisit les places (``LootPlan``)
            return [], []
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

    def _last_drop(self):
        return self.changed

    def _learn(self, report):
        if self.cuts:  # pousses, bâtons ou pommes mêlés aux bûches : rien à attribuer
            self.learning = {"learned": False, "reason": "obstacles_cut"}
            return
        super()._learn(report)

    def _evidence(self):
        evidence = super()._evidence()
        ground = [self.goal.at[1], *(block[1] for block in self.series.broken)]
        # centre le plus haut visable depuis le pied de l'arbre
        limit = min(ground) + 1.62 + self._reach + 0.5 - REACH_MARGIN - STAND_MARGIN
        left = [entry["block"] for entry in self.series.closed if entry["reason"] == "out_of_reach"]
        left += [list(block) for block, (reason, _) in self.parked.items() if reason == "out_of_reach"]
        evidence["tree"] = {"obstacles_cut": list(self.cuts), "stands": [dict(entry) for entry in self.stands],
                            "logs_left": [b for b in evidence["remaining"] if self._known(b) == self.goal.block],
                            "too_high": [b for b in left if b[1] + 0.5 > limit],
                            "pillars": [{k: v for k, v in entry.items() if k != "logs_before"}
                                        for entry in self.pillars if entry["height"] or "stopped_by" in entry],
                            "pillar_left": [list(block) for block in self.pillar]}
        return evidence


__all__ = ["TreeRun", "is_soft"]
