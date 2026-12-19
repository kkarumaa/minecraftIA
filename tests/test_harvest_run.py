"""But ``harvest`` (docs/monde-recolter.md) : exécuteur ``HarvestRun`` **en simulation**. Monde en mémoire (blocs,
objets au sol, joueur, outil, inventaire, carte du terrain, horloge) derrière l'interface ``GoalEnv`` ; visée,
cassage, prise d'outil et marche y suivent les refus et les preuves du moteur. Aucune entrée réelle, aucune fenêtre
Minecraft."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.block_break import parse_breaking
from minecraftia.collect_drops import CollectSettings
from minecraftia.goals import Outcome, parse_goal, run_goal
from minecraftia.harvest import HarvestGoal, eye_distance
from minecraftia.harvest_run import HarvestRun, announce_harvest
from minecraftia.screen_target import aim_angles
from minecraftia.state import Zone
from minecraftia.terrain import TerrainMap
from test_collect_run import SeriesEnv
from test_sub_missions import Fixture, delegate, statuses

LOG, LEAVES, AXE = "minecraft:oak_log", "minecraft:oak_leaves", "minecraft:wooden_axe"
ZONE = Zone((100.5, 65.0, 100.5), (93, 62, 93), (112, 76, 112), 20, 2)
TRUNK = [(104, y, 100) for y in range(65, 70)]  # cinq bûches ; depuis (100,5 ; 65 ; 100,5), la 5e est hors de portée
FAR_START = (100.5, 65.0, 100.5)
NEAR_START = (103.5, 65.0, 100.5)  # dans la boîte de ramassage de la base du tronc : ramassage pendant l'appui
REACH = 4.5


def ground_terrain(solid=()):
    """Sol plein à y = 64 (x 95 à 110, z 95 à 106), deux cases vides au-dessus, sauf les blocs ``solid`` (inscrits
    pleins, identifiant connu)."""
    terrain = TerrainMap()
    solid = dict(solid)
    for x in range(95, 111):
        for z in range(95, 107):
            terrain.observe((x, 64, z), "solid", "minecraft:stone", 0.0, "probe")
            for y in (65, 66):
                if (x, y, z) not in solid:
                    terrain.observe((x, y, z), "empty", None, 0.0, "probe")
    for block, name in solid.items():
        terrain.observe(block, "solid", name, 0.0, "probe")
    return terrain


class HarvestEnv(SeriesEnv):
    """Monde simulé d'une récolte. ``blocks`` : bloc -> identifiant ; ``obstructions`` : candidat -> bloc qui arrête le
    regard ; ``tools`` : haches dans l'inventaire (``uses`` cassages chacune avant de casser) ; ``drops_per_block`` :
    objets lâchés par bloc cassé (``{bloc: n}`` pour en changer un) ; ``refuse_break`` : code de refus de
    ``break_block`` (``drop_unknown``…) ; ``stop_after_breaks`` : F8 levé après ce nombre de cassages ;
    ``uncertain_at`` / ``intact`` : blocs dont le cassage est incertain ou prouvé intact. Le ramassage automatique a
    lieu pendant l'appui si le joueur est dans la boîte de ramassage du bloc où l'objet tombe."""

    def __init__(self, *, blocks=None, position=FAR_START, obstructions=None, tools=0, uses=99, breaking=True,
                 drops_per_block=None, refuse_break=None, stop_after_breaks=None, uncertain_at=(), intact=(),
                 terrain_blocks=None, **kwargs):
        super().__init__(position=position, terrain=False, **kwargs)
        self.config.zone = ZONE
        self.blocks = dict(blocks if blocks is not None else {block: LOG for block in TRUNK})
        self.terrain = ground_terrain(self.blocks if terrain_blocks is None else terrain_blocks)
        self.obstructions = dict(obstructions or {})
        self.tools, self.uses, self.held, self.wear = tools, uses, None, 0
        self.breaking = (parse_breaking({"breaking": {"blocks": [LOG], "require_drop": False}}, ZONE, ())
                         if breaking is True else breaking or None)
        self.block_tags = None
        self.break_reach = REACH
        self.drops_per_block = drops_per_block or {}
        self.refuse_break, self.stop_after_breaks = refuse_break, stop_after_breaks
        self.uncertain_at, self.intact = set(uncertain_at), set(intact)
        self.yaw, self.pitch, self.target = 0.0, 0.0, None
        self.contexts, self.learned, self.broken = {}, [], []
        self.reference_reads = 0
        self.drop_field = "expected"  # champ ``drop`` du résultat de cassage (le moteur le rend)

    # -- lectures ------------------------------------------------------------------------------------------------
    def observe(self):
        from types import SimpleNamespace

        reading = SimpleNamespace(screen=self.screen, position=self.position, target=self.target, yaw=self.yaw,
                                  pitch=self.pitch)
        return SimpleNamespace(reading=reading, menu_kind=self.menu_kind, cursor_empty=True)

    def break_key(self, at):
        return self.contexts.get(tuple(at))

    def learn_drop(self, at, gain, *, nothing=False):
        self.learned.append((tuple(at), dict(gain), nothing))

    # -- pas -------------------------------------------------------------------------------------------------
    def propose(self, name, args):
        self.check_stop()
        if name == "hold_item":
            self.log.append((name, args))
            if self.tools <= 0:
                return Outcome("refused", "no_tool : aucun outil adapté dans l'inventaire.", "precondition")
            self.held, self.wear = AXE, 0
            return Outcome("confirmed")
        if name == "target":
            return self.aim(tuple(args["target"]), args)
        if name == "break_block":
            return self.break_block(tuple(args["target"]), args)
        return super().propose(name, args)

    def aim(self, block, args):
        self.log.append(("target", args))
        if eye_distance(self.position, block) > REACH:
            return Outcome("refused", "out_of_reach : bloc hors de portée.", "precondition")
        self.yaw, self.pitch = aim_angles(self.position, block, self.yaw)
        # ``None`` : le regard part dans le ciel (rien de visé) ; un obstacle cassé ne gêne plus
        if block in self.obstructions and (self.obstructions[block] is None or self.obstructions[block] in self.blocks):
            self.target = self.obstructions[block]
            return Outcome("refused", "target_obstructed : Un autre bloc est visé.", "precondition")
        if block not in self.blocks:
            self.target = None
            return Outcome("refused", "target_not_reached : visée non aboutie.", "precondition")
        self.target = block
        return Outcome("confirmed")

    def break_block(self, block, args):
        self.log.append(("break_block", args))
        if self.target != block:
            return Outcome("refused", "target_mismatch : le bloc visé n'est pas celui demandé.", "precondition")
        if self.blocks.get(block) != args["block"]:
            return Outcome("refused", "block_mismatch : L'identifiant du bloc visé diffère.", "precondition")
        if self.refuse_break is not None:
            return Outcome("refused", f"{self.refuse_break} : refus du moteur.", "precondition")
        if args.get("collect"):  # comme ScreenControl._break_reference : référence lue avant l'appui, conservée
            if self.known is None:
                self.read_player("full")
                self.reference_reads += 1
        else:
            self.known = None
        found = {"status": "broken", "position": list(block), "block": args["block"], "released": "broken",
                 "drop": self.drop_field}
        if block in self.uncertain_at:
            return Outcome("uncertain", "Cassage non prouvé.", "effect_unverified",
                           {"break": {**found, "status": "uncertain", "reason": "unreadable"}})
        if block in self.intact:
            return Outcome("failed", "Bloc intact prouvé.", "action_failed",
                           {"break": {**found, "status": "not_broken", "released": "timeout"}})
        self.contexts[block] = ("1.20.6", args["block"], self.held or "empty")
        del self.blocks[block]
        self.terrain.cleared(block, self.clock)
        self.target = None
        self.broken.append(block)
        self.clock += 1.0
        land = self.landing(block)
        count = self.drops_per_block.get(block, 1)
        if count:
            self.drops.append({"at": land, "item": args["block"], "count": count, "ready": self.clock,
                               "taken": False})
        self.pickups()  # ramassage possible pendant l'appui
        if self.held == AXE:
            self.wear += 1
            if self.wear >= self.uses:
                self.tools, self.held = self.tools - 1, None
                found["tool_broken"], found["held_after"] = True, None
        if self.stop_after_breaks is not None and len(self.broken) >= self.stop_after_breaks:
            self.stop_flag = True
        return Outcome("confirmed", data={"break": found})

    def landing(self, block):
        x, y, z = block
        while y > 65 and (x, y - 1, z) not in self.blocks:
            y -= 1
        return (x, y, z)

    def inputs(self):
        return [name for name, _ in self.log]


def harvest(env, **goal):
    goal = HarvestGoal(**{"at": TRUNK[0], "block": LOG, **goal})
    run = HarvestRun(goal, env, settings=CollectSettings(search_moves=0))
    return run, run.run()


def count(report):
    return {entry["item"]: entry["count"] for entry in report.produced}


class TrunkTests(unittest.TestCase):
    def test_a_trunk_of_five_logs_whose_fifth_is_out_of_reach(self):
        env = HarvestEnv(tools=1)
        _, report = harvest(env)
        self.assertEqual((report.status, report.reason), ("succeeded", "harvested"), report.evidence)
        evidence = report.evidence
        self.assertEqual(evidence["broken"], [list(block) for block in TRUNK[:4]])
        self.assertEqual(evidence["closed"][-1]["block"], list(TRUNK[4]))
        self.assertEqual(evidence["closed"][-1]["reason"], "out_of_reach")
        self.assertIn(list(TRUNK[4]), evidence["remaining"])
        self.assertEqual(evidence["series_ended"], "out_of_reach")
        self.assertEqual(count(report), {LOG: 4})  # gain de toute la série, une seule preuve
        # Une lecture complète avant le premier appui (référence), une seule preuve à la fin.
        self.assertEqual(env.reads.count("full"), 2)
        self.assertEqual(env.reference_reads, 1)
        # Aucun déplacement pendant la série : la marche n'apparaît qu'après le dernier cassage.
        inputs = env.inputs()
        last_break = max(i for i, name in enumerate(inputs) if name == "break_block")
        self.assertNotIn("walk_segment", inputs[:last_break])
        self.assertEqual(inputs[0], "hold_item")
        self.assertEqual(inputs.count("break_block"), 4)
        self.assertEqual(inputs.count("target"), 4)  # la 5e est close sans entrée (portée calculée)
        # Apprentissage : même clé pour les 4 blocs, gain divisible : une bûche par bloc.
        self.assertEqual(env.learned, [(TRUNK[0], {LOG: 1}, False)])
        self.assertEqual(evidence["learning"]["reason"], "divided")
        self.assertEqual(evidence["collect"]["status"], "succeeded")

    def test_a_leaf_in_front_of_a_log_closes_it_as_obstructed_with_the_blocking_block(self):
        leaf = (103, 68, 100)
        env = HarvestEnv(blocks={**{block: LOG for block in TRUNK}, leaf: LEAVES}, obstructions={TRUNK[3]: leaf})
        _, report = harvest(env, tool=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        evidence = report.evidence
        self.assertEqual(evidence["broken_count"], 3)
        self.assertEqual(evidence["closed"], [{"block": list(TRUNK[3]), "reason": "obstructed", "by": list(leaf)}])
        self.assertEqual(evidence["remaining"], [list(TRUNK[3])])
        self.assertNotIn("hold_item", env.inputs())
        self.assertEqual(env.inputs().count("break_block"), 3)  # jamais d'appui sur le bloc masqué

    def test_a_different_block_above_ends_the_column_without_any_press_on_it(self):
        blocks = {TRUNK[0]: LOG, TRUNK[1]: LOG, TRUNK[2]: LEAVES}
        env = HarvestEnv(blocks=blocks, tools=1)
        _, report = harvest(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        evidence = report.evidence
        self.assertEqual(evidence["broken"], [list(TRUNK[0]), list(TRUNK[1])])
        self.assertEqual(evidence["closed"][0]["reason"], "not_same_block")
        self.assertEqual(evidence["remaining"], [])  # un bloc d'un autre type n'est pas « à récolter »
        self.assertIn(TRUNK[2], env.blocks)  # la feuille est intacte
        self.assertEqual(count(report), {LOG: 2})

    def test_max_blocks_bounds_the_series(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5))
        _, report = harvest(env, max_blocks=2, tool=False)
        self.assertEqual(report.evidence["broken_count"], 2)
        self.assertEqual(report.evidence["series_ended"], "max_blocks")
        self.assertIn(list(TRUNK[2]), report.evidence["remaining"])


class FollowingTests(unittest.TestCase):
    def test_each_break_announces_the_next_reachable_log_then_clears_it(self):
        env = HarvestEnv(tools=1)
        announced = []
        env.prepare_next = announced.append
        _, report = harvest(env)
        self.assertEqual(report.evidence["broken"], [list(block) for block in TRUNK[:4]])
        # la 5e bûche est hors de portée : rien n'est annoncé pendant le dernier cassage
        self.assertEqual(announced, [TRUNK[1], None, TRUNK[2], None, TRUNK[3], None, None, None])


class ToolTests(unittest.TestCase):
    def test_the_tool_is_taken_then_breaks_during_the_series_and_is_asked_again(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), tools=1, uses=2)
        _, report = harvest(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        tool = report.evidence["tool"]
        self.assertEqual(tool["tool_broken"], 1)
        self.assertEqual([hold["status"] for hold in tool["holds"]], ["confirmed", "refused"])
        inputs = env.inputs()
        second_hold = [i for i, name in enumerate(inputs) if name == "hold_item"][1]
        self.assertEqual(inputs[second_hold - 1], "break_block")  # juste après le cassage qui a cassé l'outil
        self.assertEqual(report.evidence["broken_count"], 5)  # la série continue à main nue
        # Clés différentes (hache, puis main vide) : rien n'est appris de la série.
        self.assertEqual(env.learned, [])
        self.assertEqual(report.evidence["learning"]["reason"], "keys_differ")

    def test_a_refused_hold_item_does_not_stop_the_goal(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), tools=0)
        _, report = harvest(env, max_blocks=3)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(report.evidence["tool"]["holds"][0]["status"], "refused")
        self.assertEqual(env.inputs().count("hold_item"), 1)
        self.assertEqual(report.evidence["broken_count"], 3)

    def test_an_engine_refusal_that_holds_for_every_block_ends_the_series(self):
        env = HarvestEnv(tools=0, refuse_break="drop_unknown")
        _, report = harvest(env)
        self.assertEqual((report.status, report.reason), ("blocked", "nothing_broken"), report.evidence)
        self.assertEqual(report.evidence["series_ended"], "drop_unknown")
        self.assertEqual(report.evidence["first_refusal"], "drop_unknown")
        self.assertEqual(env.inputs().count("break_block"), 1)  # aucun autre candidat sondé
        self.assertNotIn("walk_segment", env.inputs())


class SafetyAndStopTests(unittest.TestCase):
    def test_f8_in_the_middle_of_the_series_stops_without_any_further_input(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), stop_after_breaks=2)
        _, report = harvest(env, tool=False)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"), report.evidence)
        self.assertEqual(report.evidence["broken_count"], 2)
        self.assertEqual(env.inputs()[-1], "break_block")
        self.assertNotIn("walk_segment", env.inputs())

    def test_an_uncertain_break_stops_the_goal_and_is_never_pressed_again(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), uncertain_at={TRUNK[1]})
        _, report = harvest(env, tool=False)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(env.inputs().count("break_block"), 2)
        self.assertEqual(env.inputs()[-1], "break_block")

    def test_a_proven_intact_block_closes_the_candidate(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), intact={TRUNK[2]})
        _, report = harvest(env, tool=False)
        self.assertEqual(report.status, "succeeded")
        self.assertEqual(report.evidence["closed"][0]["reason"], "not_broken")
        self.assertEqual(report.evidence["broken_count"], 2)

    def test_the_support_block_and_the_blocks_overhead_are_never_candidates(self):
        # Le joueur se tient sur une bûche (104, 64, 101) d'un tas relié au tronc ; une bûche du tas est au-dessus de
        # sa tête (104, 67, 101).
        under, overhead = (104, 64, 101), (104, 67, 101)
        logs = [(104, 65, 100), (104, 66, 100), (104, 67, 100), overhead, (104, 64, 100), under]
        blocks = {block: LOG for block in logs}
        env = HarvestEnv(blocks=blocks, position=(104.5, 65.0, 101.5), terrain_blocks=blocks)
        _, report = harvest(env, shape="connected", tool=False, collect=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        closed = {tuple(entry["block"]): entry["reason"] for entry in report.evidence["closed"]}
        self.assertEqual(closed[under], "unsafe_support")
        self.assertEqual(closed[overhead], "unsafe_overhead")
        self.assertIn(under, env.blocks)
        self.assertIn(overhead, env.blocks)
        aimed = [tuple(args["target"]) for name, args in env.log if name == "target"]
        self.assertNotIn(under, aimed)
        self.assertNotIn(overhead, aimed)
        self.assertEqual(report.evidence["broken_count"], 4)

    def test_without_the_breaking_key_nothing_is_sent(self):
        env = HarvestEnv(breaking=False)
        _, report = harvest(env)
        self.assertEqual((report.status, report.reason), ("blocked", "breaking_not_permitted"))
        self.assertEqual(env.inputs(), [])
        self.assertEqual(env.reads, [])

    def test_a_block_outside_the_breaking_permission_is_refused_at_the_start(self):
        env = HarvestEnv()
        env.breaking = parse_breaking({"breaking": {"blocks": ["minecraft:stone"]}}, ZONE, ())
        _, report = harvest(env)
        self.assertEqual((report.status, report.reason, report.evidence["code"]),
                         ("blocked", "not_permitted", "block_not_allowed"))
        self.assertEqual(env.inputs(), [])


class CollectAndLearningTests(unittest.TestCase):
    def test_the_inventory_reference_is_taken_before_the_first_press_and_kept_through_the_series(self):
        env = HarvestEnv(position=NEAR_START)  # objets ramassés pendant les appuis
        _, report = harvest(env, max_blocks=3, tool=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.reference_reads, 1)  # avant le premier appui, une seule fois
        self.assertEqual(env.reads, ["full", "full"])  # référence, puis une seule preuve à la fin
        self.assertEqual(count(report), {LOG: 3})  # déjà ramassés pendant l'appui : comptés contre la référence
        self.assertEqual(report.evidence["collect"]["evidence"]["reference"], True)

    def test_a_gain_that_does_not_divide_by_the_number_of_blocks_is_not_learned(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), drops_per_block={TRUNK[0]: 2})
        _, report = harvest(env, max_blocks=3, tool=False)
        self.assertEqual(count(report), {LOG: 4})
        self.assertEqual(env.learned, [])
        self.assertEqual(report.evidence["learning"]["reason"], "gain_not_divisible")

    def test_a_series_never_learns_nothing(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5), drops_per_block={block: 0 for block in TRUNK})
        _, report = harvest(env, max_blocks=2, tool=False)
        self.assertEqual((report.status, report.reason), ("blocked", "drops_missing"), report.evidence)
        self.assertEqual(report.evidence["broken_count"], 2)
        self.assertFalse(any(nothing for _, _, nothing in env.learned))
        self.assertFalse(report.evidence["learning"]["learned"])

    def test_the_final_collect_walks_to_the_lowest_broken_block(self):
        env = HarvestEnv()
        _, report = harvest(env, tool=False)
        self.assertEqual(report.evidence["collect"]["evidence"]["column_mode"], True)
        self.assertEqual([math.floor(env.position[0]), math.floor(env.position[2])], [104, 100])

    def test_without_collect_no_inventory_is_read_and_nothing_is_learned(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5))
        _, report = harvest(env, collect=False, tool=False, max_blocks=2)
        self.assertEqual((report.status, report.reason), ("succeeded", "harvested"))
        self.assertEqual(env.reads, [])
        self.assertEqual(env.learned, [])
        self.assertTrue(all("collect" not in args for name, args in env.log if name == "break_block"))


class ConnectedTests(unittest.TestCase):
    def test_connected_neighbours_are_taken_nearest_first(self):
        logs = [(104, 65, 100), (104, 65, 101), (104, 65, 99), (105, 65, 100)]
        env = HarvestEnv(blocks={block: LOG for block in logs}, position=(102.5, 65.0, 100.5))
        _, report = harvest(env, shape="connected", tool=False, collect=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        broken = [tuple(block) for block in report.evidence["broken"]]
        self.assertEqual(broken[0], logs[0])
        self.assertEqual(set(broken), set(logs))
        distances = [eye_distance((102.5, 65.0, 100.5), block) for block in broken[1:]]
        self.assertEqual(broken[-1], (105, 65, 100))  # le plus loin en dernier
        self.assertLessEqual(distances[0], distances[-1])
        # Voisins vides connus par la carte : clos sans entrée.
        self.assertTrue(any(entry["reason"] == "known_empty" for entry in report.evidence["closed"]))
        self.assertLessEqual(report.evidence["probes"], report.evidence["max_probes"])

    # Essai 10.102 (2026-12-18), étape 11 : une bûche du tas cachée par une autre bûche du tas, voisine d'une face,
    # restait close ``obstructed`` et la bûche qui gênait n'était jamais découverte.
    START = (104.5, 65.0, 101.9)  # disposition de l'essai : le joueur à côté de la bûche qui gêne
    BASE, HIDDEN, BLOCKER = (104, 65, 100), (103, 65, 100), (103, 65, 101)

    def test_a_log_hidden_by_another_log_of_the_pile_is_taken_after_it(self):
        logs = [self.BASE, self.HIDDEN, self.BLOCKER]
        env = HarvestEnv(blocks={block: LOG for block in logs}, position=self.START,
                         obstructions={self.HIDDEN: self.BLOCKER})
        _, report = harvest(env, at=self.BASE, shape="connected", tool=False, collect=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        broken = [tuple(block) for block in report.evidence["broken"]]
        self.assertEqual(set(broken), set(logs))
        self.assertLess(broken.index(self.BLOCKER), broken.index(self.HIDDEN))
        self.assertNotIn(list(self.HIDDEN), report.evidence["remaining"])
        self.assertFalse(any(entry["reason"] == "obstructed" for entry in report.evidence["closed"]))
        # jamais d'appui sur la bûche masquée tant qu'elle l'était
        presses = [tuple(args["target"]) for name, args in env.log if name == "break_block"]
        self.assertEqual(presses.count(self.HIDDEN), 1)
        self.assertLess(presses.index(self.BLOCKER), presses.index(self.HIDDEN))

    def test_a_log_hidden_by_a_neighbouring_leaf_stays_obstructed_and_the_leaf_is_never_pressed(self):
        blocks = {self.BASE: LOG, self.HIDDEN: LOG, self.BLOCKER: LEAVES}
        env = HarvestEnv(blocks=blocks, position=self.START, obstructions={self.HIDDEN: self.BLOCKER})
        _, report = harvest(env, at=self.BASE, shape="connected", tool=False, collect=False)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(report.evidence["broken"], [list(self.BASE)])
        closed = {tuple(entry["block"]): entry for entry in report.evidence["closed"]}
        self.assertEqual(closed[self.BLOCKER]["reason"], "not_same_block")
        self.assertEqual(closed[self.HIDDEN]["reason"], "obstructed")
        self.assertEqual(closed[self.HIDDEN]["by"], list(self.BLOCKER))
        self.assertIn(list(self.HIDDEN), report.evidence["remaining"])
        self.assertIn(self.BLOCKER, env.blocks)  # la feuille est intacte : refus avant tout appui
        self.assertEqual(len(env.broken), 1)

    def test_a_block_hit_behind_an_empty_cell_closes_it_as_seen_empty_without_new_candidate(self):
        # Case vide voisine de la base : le regard vers son centre la traverse et touche le bloc derrière elle (voisin
        # d'une face). Ce n'est ni un obstacle ni un bloc à récolter (essai 10.102 : sol rendu « obstructed », ajouté
        # au reste et sondé).
        ground = (103, 65, 99)  # sur le rayon, au-delà de la face nord de la case vide
        blocks = {self.BASE: LOG, ground: "minecraft:stone"}
        env = HarvestEnv(blocks=blocks, position=self.START, obstructions={self.HIDDEN: ground})
        env.terrain = TerrainMap()  # la case n'est pas connue vide : elle est sondée par la visée
        for x in range(100, 108):
            for z in range(97, 104):
                env.terrain.observe((x, 64, z), "solid", "minecraft:stone", 0.0, "probe")
        _, report = harvest(env, at=self.BASE, shape="connected", tool=False, collect=False)
        closed = {tuple(entry["block"]): entry for entry in report.evidence["closed"]}
        aimed = [tuple(args["target"]) for name, args in env.log if name == "target"]
        self.assertIn(self.HIDDEN, aimed)
        self.assertEqual(closed[self.HIDDEN]["reason"], "seen_empty")
        self.assertEqual(closed[self.HIDDEN]["by"], list(ground))
        self.assertNotIn(list(self.HIDDEN), report.evidence["remaining"])
        self.assertNotIn(ground, aimed)
        self.assertEqual(report.evidence["broken"], [list(self.BASE)])

    def test_nothing_targeted_with_the_view_on_the_centre_closes_it_as_seen_empty(self):
        above = (104, 66, 100)  # case vide au-dessus de la base : le regard vers son centre part dans le ciel
        env = HarvestEnv(blocks={self.BASE: LOG}, position=self.START, obstructions={above: None})
        env.terrain = TerrainMap()
        _, report = harvest(env, at=self.BASE, shape="connected", tool=False, collect=False)
        closed = {tuple(entry["block"]): entry for entry in report.evidence["closed"]}
        self.assertEqual(closed[above], {"block": list(above), "reason": "seen_empty", "by": None})
        self.assertNotIn(list(above), report.evidence["remaining"])

    def test_a_blocking_block_that_is_not_a_neighbour_still_closes_the_candidate(self):
        far = (103, 66, 102)  # ni voisin d'une face du candidat, ni candidat
        blocks = {self.BASE: LOG, self.HIDDEN: LOG, far: LOG}
        env = HarvestEnv(blocks=blocks, position=self.START, obstructions={self.HIDDEN: far})
        _, report = harvest(env, at=self.BASE, shape="connected", tool=False, collect=False)
        closed = {tuple(entry["block"]): entry for entry in report.evidence["closed"]}
        self.assertEqual(closed[self.HIDDEN]["reason"], "obstructed")
        self.assertIn(far, env.blocks)
        self.assertNotIn(far, [tuple(args["target"]) for name, args in env.log if name == "target"])


class DropColumnTests(unittest.TestCase):
    """Essai 10.102 (2026-12-18) : le ramassage final ne visitait que la colonne du bloc cassé le plus bas ; les objets
    d'un tas étalé sur d'autres colonnes restaient au sol. Une visite non finale (sans menu, sans preuve) par autre
    colonne de chute, puis la preuve finale une seule fois."""

    PILE = [(103, 65, z) for z in (100, 101, 102, 103)]  # tas relié sur quatre colonnes
    START = (100.5, 65.0, 101.5)  # à portée de cassage, hors des boîtes de ramassage

    def run_pile(self, **kwargs):
        env = HarvestEnv(blocks={block: LOG for block in self.PILE}, position=self.START, **kwargs)
        _, report = harvest(env, at=self.PILE[1], shape="connected", tool=False)
        return env, report

    def test_every_drop_column_is_visited_and_the_whole_gain_is_proven_once(self):
        env, report = self.run_pile()
        self.assertEqual(report.status, "succeeded", report.evidence)
        evidence = report.evidence
        self.assertEqual(evidence["broken_count"], 4)
        self.assertEqual(evidence["collect"]["evidence"]["gain"], {LOG: 4})
        visited = evidence["drop_columns"]["visited"]
        self.assertTrue(visited)
        self.assertTrue(all(entry["reason"] == "drops_pending_proof" for entry in visited))
        # une lecture complète de référence (avant le premier appui) et une seule de preuve, à la fin
        self.assertEqual(env.reads.count("full"), 2)
        self.assertEqual(env.learned, [(self.PILE[1], {LOG: 1}, False)])  # gain divisé : une bûche par bloc

    def test_the_tour_stops_early_when_the_hotbar_hint_already_shows_one_item_per_block(self):
        _, report = self.run_pile()
        drop = report.evidence["drop_columns"]
        # 1re visite : 2 bûches dans la barre ; 2e : 4 (une par bloc) : la dernière colonne n'est pas visitée
        self.assertEqual([entry["hint_gain"] for entry in drop["visited"]], [{LOG: 2}, {LOG: 4}])
        self.assertEqual(drop["skipped"], [[103, 103]])
        self.assertEqual(report.evidence["collect"]["evidence"]["gain"], {LOG: 4})  # la preuve reste finale

    def test_without_an_expected_drop_the_hint_never_shortens_the_tour(self):
        env = HarvestEnv(blocks={block: LOG for block in self.PILE}, position=self.START)
        env.drop_field = "unknown"
        _, report = harvest(env, at=self.PILE[1], shape="connected", tool=False)
        drop = report.evidence["drop_columns"]
        self.assertEqual(len(drop["visited"]) + 1, 4)  # toutes les autres colonnes, puis la finale
        self.assertEqual(drop["skipped"], [])

    def test_a_single_column_trunk_makes_no_extra_visit(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5))
        _, report = harvest(env, tool=False)
        self.assertNotIn("drop_columns", report.evidence)
        self.assertEqual(env.reads.count("full"), 2)

    def test_columns_beyond_the_bound_are_reported_skipped(self):
        import minecraftia.harvest_run as module

        previous = module.MAX_DROP_COLUMNS
        module.MAX_DROP_COLUMNS = 2
        try:
            env = HarvestEnv(blocks={block: LOG for block in self.PILE}, position=self.START)
            env.drop_field = "unknown"
            _, report = harvest(env, at=self.PILE[1], shape="connected", tool=False)
        finally:
            module.MAX_DROP_COLUMNS = previous
        drop = report.evidence["drop_columns"]
        self.assertEqual(len(drop["visited"]), 1)
        self.assertEqual(len(drop["skipped"]), 2)

    def test_the_announce_counts_the_extra_visits_for_a_connected_series(self):
        column = announce_harvest(HarvestGoal(at=TRUNK[0], block=LOG))
        connected = announce_harvest(HarvestGoal(at=TRUNK[0], block=LOG, shape="connected"))
        self.assertGreater(connected["actions_bound"], column["actions_bound"])
        self.assertGreater(connected["deadline_seconds"], column["deadline_seconds"])


class GoalInterfaceTests(unittest.TestCase):
    def test_parse_goal_and_run_goal_accept_harvest(self):
        env = HarvestEnv(position=(102.5, 65.0, 100.5))
        goal = {"kind": "harvest", "at": list(TRUNK[0]), "block": "oak_log", "max_blocks": 2, "tool": False,
                "collect": False}
        self.assertIsInstance(parse_goal(goal, env.config), HarvestGoal)
        report = run_goal(env, goal)
        self.assertEqual((report.status, report.reason), ("succeeded", "harvested"), report.evidence)
        self.assertEqual(run_goal(env, {**goal, "shape": "sphere"}).reason, "invalid_goal")

    def test_the_announce_bounds_actions_and_time(self):
        goal = HarvestGoal(TRUNK[0], LOG)
        announce = announce_harvest(goal)
        self.assertEqual(set(announce), {"deadline_seconds", "next_poll_seconds", "actions_bound", "cook_seconds"})
        self.assertGreaterEqual(announce["actions_bound"], 2 * goal.max_probes)
        self.assertGreater(announce["deadline_seconds"], announce_harvest(HarvestGoal(TRUNK[0], LOG, max_blocks=1,
                                                                                      collect=False))[
            "deadline_seconds"])


class AdapterTests(unittest.TestCase):
    """Transport du champ ``break`` jusqu'au but : ``ScreenGoalEnv.propose`` et ``SubMissionMixin.goal_performer``."""

    def test_the_screen_goal_env_passes_the_break_field_and_the_session_permissions(self):
        from types import SimpleNamespace

        from runtime.screen_goals import ScreenGoalEnv

        found = {"status": "broken", "position": list(TRUNK[0]), "tool_broken": True}
        engine = SimpleNamespace(config=SimpleNamespace(zone=ZONE), observe=lambda: "obs",
                                 propose=lambda name, args, observation, internal: {"status": "confirmed",
                                                                                    "break": found})
        key = ("1.20.6", LOG, AXE)
        control = SimpleNamespace(breaking="permissions", block_tags=None, last_batch=None,
                                  break_limits=SimpleNamespace(reach=4.5), break_contexts={TRUNK[0]: {"key": key}})
        env = ScreenGoalEnv(engine, control)
        outcome = env.propose("break_block", {"target": list(TRUNK[0]), "block": LOG, "collect": True})
        self.assertEqual((outcome.status, outcome.data["break"]), ("confirmed", found))
        self.assertEqual((env.breaking, env.break_reach), ("permissions", 4.5))
        self.assertEqual((env.break_key(TRUNK[0]), env.break_key(TRUNK[1])), (key, None))

    def test_the_goal_performer_returns_the_break_field(self):
        from types import SimpleNamespace

        from minecraftia.sub_missions import SubMissionMixin

        found = {"status": "broken", "position": list(TRUNK[0])}
        fake = SimpleNamespace(active=SimpleNamespace(step_no=0, request_id="sub", step_ids=[], mission_id="m",
                                                     run=SimpleNamespace(objective="")),
                               MAX_LOCAL_ATTEMPTS=3, hotbar_full_retry=lambda *args: None,
                               perform=lambda *args, **kwargs: {"status": "finished",
                                                                "result": {"status": "confirmed", "break": found}})
        answer = SubMissionMixin.goal_performer(fake, "break_block", {}, None)
        self.assertEqual(answer["break"], found)
        fake.perform = lambda *args, **kwargs: {"status": "finished", "result": {"status": "confirmed"}}
        self.assertNotIn("break", SubMissionMixin.goal_performer(fake, "target", {}, None))


class DelegateTests(Fixture, unittest.TestCase):
    """``delegate`` d'un but ``harvest`` par le serveur JSON : vraie ``ManagedSession`` et mémoire SQLite, monde de
    récolte simulé."""

    KIND = "json"
    GOAL = {"kind": "harvest", "at": list(TRUNK[0]), "block": LOG, "max_blocks": 3, "tool": False}

    def test_a_harvest_goal_answers_at_once_then_succeeds(self):
        rig, env = self.rig(), HarvestEnv(position=(102.5, 65.0, 100.5))
        rig.session.goal_env_factory = lambda performer: env
        rig.session.collect_settings = CollectSettings(search_moves=0)
        replies = self.serve(rig, [delegate("sub", self.GOAL), *statuses(80)])
        first = replies[0].value
        self.assertEqual((first["status"], first["kind"]), ("in_progress", "goal"), replies[0].error)
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["status"]), ("succeeded", "succeeded"), final["result"])
        report = final["result"]["report"]
        self.assertEqual((report["reason"], report["evidence"]["broken_count"]), ("harvested", 3))

    def test_without_the_breaking_key_delegate_is_refused_at_once_without_a_row(self):
        rig, env = self.rig(), HarvestEnv(breaking=False)
        rig.session.goal_env_factory = lambda performer: env
        replies = self.serve(rig, [delegate("sub", self.GOAL)])
        self.assertEqual(replies[0].error["code"], "breaking_not_permitted", replies[0].error)
        self.assertIsNone(self.record(rig))
        self.assertEqual(env.inputs(), [])


if __name__ == "__main__":
    unittest.main()
