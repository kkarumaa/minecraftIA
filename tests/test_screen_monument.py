"""But ``monument`` (tâche D5, docs/eau-et-bateaux.md), du but aux touches, **en simulation** : ``MonumentRun``,
``ScreenGoalEnv``, ``Engine``, ``ScreenControl`` et ``ScreenInputs`` réels ; bureau, eau, blocs, gardiens et horloge
simulés. Les menus (lecture des effets, potion, objet tenu, inventaire) sont remplacés par leur seul effet : ils ont
leurs propres tests. Aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, INVENTORY_NEUTRAL, ScreenControl
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_monument import MONUMENT_CAPABILITIES, KnownReturn
from runtime.screen_swim import SWIM_CAPABILITIES

import screen_fixtures as fx
from cave_sim import CaveWorld
from minecraftia.block_break import parse_breaking
from minecraftia.breath_trip import DEFAULT_TRIP_LIMITS
from minecraftia.collect_drops import PLAYER_SLOTS, PlayerReading
from minecraftia.effects import WATER_BREATHING
from minecraftia.engine import RULES, Engine
from minecraftia.goals import _Stop
from minecraftia.monument import push_doubts
from minecraftia.monument_run import MonumentRun, parse_monument_goal, run_monument_goal
from minecraftia.screen_input import InputRefused, resolve_binding
from minecraftia.screen_target import aim_angles, eye_position
from minecraftia.state import Uncertain
from minecraftia.survival import parse_fighting
from minecraftia.terrain import TerrainMap
from minecraftia.water_map import DEDUCED, FluidCell, FluidMap, crossed_to
from monument_sim import BRICKS, LOW, PICKAXE, PRISMARINE, STAND, TOP, MonumentWorld, SiteObserver, SiteTracker, chart
from test_monument import MONUMENT
from test_screen_dive import HELD
from test_screen_immersed import Sight
from test_screen_swim import CONFIG, SwimCase
from water_fight_sim import Creature
from water_sim import STONE

GUARDIAN, ELDER = "minecraft:guardian", "minecraft:elder_guardian"
FIGHTING = {"fighting": {"entities": [GUARDIAN]}}
MENUS = ("read_effects", "drink_potion", "hold_item")
QUIET = {**MONUMENT, "guardians": False}
AWAY = -60.0  # lacet d'un gardien, à côté du regard à l'arrivée


class RaidCase(SwimCase):
    def start(self, *, seconds=250.0, potion=None, breaking=(PRISMARINE,), fighting=FIGHTING, **options):
        """``seconds`` : effet déjà actif ; ``potion`` : durée que donne la potion possédée, ``None`` : aucune."""
        self.clock = clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        profile = fx.options_profile(None, text=text + HELD)
        codes = {resolve_binding(profile, f"key.{name}"): name
                 for name in ("jump", "forward", "sneak", "left", "right", "back")}
        attack = resolve_binding(profile, "key.attack")
        names = {**codes, attack: "attack"}
        self.world = world = MonumentWorld(clock, (99.5, 65.0, 100.5), codes=codes, attack=attack, **options)
        self.terrain, self.fluids = chart(world)
        self.desktop, self.keys, self.menus = fx.FakeDesktop(clock), [], []

        def on_input(event):
            if event[0] in ("key", "button"):
                self.keys.append((clock(), names[event[1]], event[2]))
            world.on_input(event)
        self.desktop.on_input = on_input
        inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(clock), clock=clock)
        self.observer = SiteObserver(world, profile, clock)
        self.control = control = ScreenControl(
            self.observer, inputs, drop_check=lambda block, held: True, fighting=parse_fighting(fighting),
            breaking=parse_breaking({"breaking": {"blocks": list(breaking)}}, CONFIG.zone))
        control.internal = frozenset({*SWIM_CAPABILITIES, *MONUMENT_CAPABILITIES, *MENUS, "fight_entity", "scan_area"})
        control.swim_reader, control.sight_reader, control._tracker = world, Sight(world), SiteTracker(world)
        control.terrain, control.fluids = self.terrain, self.fluids
        gain = SimpleNamespace(degrees_per_count=world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)

        def look_by(*, to, **_):
            world.yaw, world.pitch = to
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        self._menus(control, seconds, potion)
        self.fatigue = lambda: False
        for target, value in (("minecraftia.engine.time", SimpleNamespace(monotonic=clock, sleep=clock.advance)),
                              ("runtime.screen_effects.look_icons", lambda control: self.look()),
                              ("runtime.screen_control.look_fatigue", lambda control: self.fatigue()),
                              ("runtime.screen_potion.run_potion", self.potions),
                              ("runtime.screen_goals.read_player", self.read_player)):
            patch = unittest.mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.env = ScreenGoalEnv(self.engine, control)
        clock.advance(0.2)
        world.run()

    # -- menus remplacés par leur effet --------------------------------------------------------------------------------

    def _menus(self, control, seconds, potion):
        self.until, self.given = self.clock() + seconds, potion
        self.icons = {WATER_BREATHING} if seconds > 0 else set()

        def hold(action, before):
            self.menus.append(("hold_item", action.item or action.kind))
        control._hold_request = control._hold_proven = lambda _: None
        control._hold_item = hold

    def potions(self, control, action, before):
        self.assertFalse(self.world.in_water, "menu ouvert ou potion bue dans l'eau")
        self.menus.append((action.label, action.quantity))
        if action.label == "drink_potion":
            if self.given is None:
                raise InputRefused("not_a_potion", "not_a_potion : aucune potion à boire.")
            self.until, self.icons = self.clock() + self.given, {WATER_BREATHING}
        left = self.until - self.clock()
        effects = {WATER_BREATHING: left} if self.icons and left > 0 else {}
        control.effects.note_panel(effects, self.clock(), "eau")
        control.last_potion = {"status": "drunk" if action.label == "drink_potion" else "read", "reason": "",
                               "effects": effects, "pressed": action.label == "drink_potion"}

    def look(self):
        return frozenset(self.icons if self.clock() < self.until else ()), self.clock()

    def read_player(self, control, source, since=None):
        self.assertFalse(self.world.in_water, "inventaire ouvert dans l'eau")
        cells = [(PICKAXE, 1), *sorted(self.world.gained.items())]
        return PlayerReading("full", tuple(cells) + (None,) * (PLAYER_SLOTS - len(cells)), session_id="eau")

    # -- issues --------------------------------------------------------------------------------------------------------

    def lose(self, world):
        self.icons.clear()
        world.breathing = False

    def ends_with(self, status, reason, goal=QUIET):
        """Fin du but, tout relâché. Rend ``evidence``."""
        self.report = found = run_monument_goal(self.env, goal)
        self.assertEqual((found.status, found.reason), (status, reason), found.evidence)
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))
        return found.evidence

    def ashore(self):
        self.assertEqual(self.world.column(), (99, 100))
        self.assertFalse(self.world.in_water)
        self.assertGreater(self.world.health, 0)

    def dry(self):
        """Refus à terre : ni touche, ni entrée dans l'eau."""
        self.assertEqual(self.keys, [])
        self.ashore()


class SuccessTests(RaidCase):
    def test_the_blocks_are_broken_proven_and_brought_ashore_before_the_effect_ends(self):
        self.start()
        found = self.ends_with("succeeded", "collected", MONUMENT)
        self.assertEqual(self.report.produced, ({"item": PRISMARINE, "count": 2},))
        self.assertEqual((found["broken"], found["left"], found["trips"], found["potions"]),
                         ([list(LOW), list(TOP)], [], 1, 0))
        self.assertEqual((len(self.pressed("attack")), found["fights"]), (2, []))
        self.assertEqual(self.menus, [("read_effects", None), ("hold_item", PRISMARINE)])
        self.assertLess(self.clock(), self.until - 10)
        self.assertEqual(self.world.health, 20)
        self.ashore()

    def test_the_player_leans_on_the_block_before_breaking_it(self):
        """Vu en jeu : l'objet dérive au bord de sa case et remonte ; du centre de la place, il était perdu."""
        self.start()
        places = []
        self.world.on_press = lambda world: places.append(world.position[0])
        self.ends_with("succeeded", "collected", MONUMENT)
        self.assertEqual(len(places), 2)
        self.assertTrue(all(103.62 <= x < 103.75 for x in places), places)

    def test_the_tool_asked_for_is_held_before_the_water(self):
        self.start()
        self.ends_with("succeeded", "collected", {**QUIET, "tool": PICKAXE})
        self.assertEqual(self.menus[-1], ("hold_item", PICKAXE))

    def test_an_owned_potion_is_drunk_ashore_when_the_effect_is_missing_or_too_short(self):
        for seconds in (0.0, 40.0):
            with self.subTest(seconds):
                self.start(seconds=seconds, potion=200.0)
                self.assertEqual(self.ends_with("succeeded", "collected")["potions"], 1)
                self.assertEqual([name for name, _ in self.menus],
                                 ["read_effects", "hold_item", "drink_potion", "hold_item"])
                self.assertEqual(self.menus[1][1], "minecraft:potion")


class RefusalTests(RaidCase):
    """Refus motivés avant l'entrée : aucune touche."""

    def test_without_enough_water_breathing(self):
        for seconds, potion, code in ((0.0, None, "effect_absent"), (40.0, None, "effect_too_short"),
                                      (0.0, 45.0, "effect_too_short")):
            with self.subTest(seconds=seconds, potion=potion):
                self.start(seconds=seconds, potion=potion)
                self.assertGreater(self.ends_with("blocked", code)["needed"], 40)
                self.dry()

    def test_without_the_permissions_of_the_session(self):
        self.start(fighting={})
        self.ends_with("blocked", "fighting_not_permitted", MONUMENT)
        self.dry()
        self.start(breaking=(STONE,))
        self.ends_with("blocked", "block_not_allowed")
        self.dry()

    def test_a_place_that_is_not_read_as_a_monument(self):
        def plain():
            for cell in ((103, 65, 100), (102, 65, 100)):
                self.terrain.placed(cell, STONE, 2.0)
        for code, change in (("monument_unrecognized", plain),
                             ("block_mismatch", lambda: self.terrain.placed(LOW, BRICKS, 2.0)),
                             ("no_floor", lambda: self.terrain.cleared((103, 62, 100), 2.0)),
                             ("no_known_way", lambda: self.fluids.cells.pop((102, 64, 100)))):
            with self.subTest(code):
                self.start()
                if code == "no_floor":  # un bloc de la famille en moins : la reconnaissance reste acquise
                    self.terrain.placed((101, 65, 100), BRICKS, 2.0)
                change()
                self.ends_with("blocked", code)
                self.assertEqual(self.menus, [])
                self.dry()

    def test_a_player_who_is_not_proven_ashore_opens_nothing(self):
        self.start()
        self.fluids.cells.pop((99, 65, 100))
        self.control._scan_area = lambda action, before: setattr(self.control, "last_scan", {"status": "done"})
        self.ends_with("blocked", "not_ashore")
        self.assertEqual(self.menus, [])
        self.dry()


class GuardianTests(RaidCase):
    def test_a_guardian_is_beaten_then_another_trip_breaks_the_blocks(self):
        self.start(seconds=400.0, creatures=[Creature(GUARDIAN, yaw=AWAY)])
        found = self.ends_with("succeeded", "collected", MONUMENT)
        fight, = found["fights"]
        self.assertEqual((fight["status"], fight["hits"], fight["head_out"]), ("gone", 2, True))
        self.assertEqual(fight["escape"]["goal"], "caller")  # sous le plafond : le retour connu de D7
        self.assertTrue(all(strike.head_under for strike in self.world.strikes))
        self.assertEqual((found["trips"], len(self.world.strikes), len(self.pressed("attack"))), (2, 2, 4))
        self.ashore()

    def test_a_guardian_is_fought_from_a_place_whose_water_is_only_deduced(self):
        self.start(seconds=400.0, creatures=[Creature(GUARDIAN, yaw=AWAY)])
        for cell in (STAND, (STAND[0], STAND[1] + 1, STAND[2])):
            self.fluids.deduced[cell] = FluidCell(DEDUCED, None, self.clock(), self.clock())
            self.fluids.cells.pop(cell)
        fight, = self.ends_with("succeeded", "collected", MONUMENT)["fights"]
        self.assertEqual((fight["status"], fight["hits"]), ("gone", 2))

    def test_low_health_flees_by_the_known_return_and_ends_the_goal(self):
        self.start(seconds=400.0, creatures=[Creature(GUARDIAN, yaw=AWAY, hp=50)])
        self.world.on_strike = lambda world: setattr(world, "health", 10)
        found = self.ends_with("blocked", "low_health", {**MONUMENT, "seconds": 240})
        self.assertEqual((found["fights"][0]["status"], found["fights"][0]["escape"]["status"]),
                         ("low_health", "head_out"))
        self.assertEqual((len(self.world.strikes), len(self.pressed("attack")), found["trips"]), (1, 1, 1))
        self.assertFalse(self.world.head_under)

    def test_a_guardian_that_the_session_does_not_permit_ends_the_trip_without_a_blow(self):
        self.start(creatures=[Creature(ELDER, yaw=AWAY)])
        found = self.ends_with("blocked", "entity_forbidden", MONUMENT)
        self.assertEqual((found["fights"][0]["status"], self.pressed("attack")), ("refused", []))
        self.ashore()

    def test_a_sweep_that_cannot_be_read_allows_no_break(self):
        self.start(seconds=400.0)
        self.control.sight_reader.known = False
        found = self.ends_with("blocked", "too_many_trips", MONUMENT)
        self.assertEqual((found["trip_end"], self.pressed("attack")), ("guardians_unknown", []))
        self.ashore()

    def test_the_retreat_is_never_more_optimistic_than_the_known_return(self):
        self.start()
        cells = tuple((x, 63, 100) for x in range(100, 104))
        trip = SimpleNamespace(plan=SimpleNamespace(to=STAND, cells=cells, back=5.0), terrain=self.terrain,
                               fluids=self.fluids, trip_limits=DEFAULT_TRIP_LIMITS)
        retreat, here = KnownReturn(trip), (103.5, 63.0, 100.5)
        self.assertEqual(retreat.seconds(here, 0.0), 5.0 + DEFAULT_TRIP_LIMITS.margin_seconds)
        # Poussé par les épines d'un gardien (vu en jeu) : le retour à la place s'ajoute.
        self.assertEqual(retreat.seconds((102.5, 63.0, 100.5), 0.0), 6.0 + DEFAULT_TRIP_LIMITS.margin_seconds)
        self.assertEqual(retreat.seconds((101.5, 63.0, 100.5), 0.0), 7.0 + DEFAULT_TRIP_LIMITS.margin_seconds)
        self.assertIsNone(retreat.seconds((100.5, 63.0, 100.5), 0.0))  # trois cases : trop loin
        self.assertIsNone(retreat.seconds((103.5, 63.0, 99.5), 0.0))  # case pleine ou inconnue
        self.terrain.placed((101, 64, 100), STONE, 2.0)
        self.assertIsNone(retreat.seconds(here, 0.0))  # retour fermé


class HurtTests(RaidCase):
    """Décision du joueur (2026-12-26) : un but à gardiens continue sous les coups tant que la santé tient 12 points."""

    def shot(self, health, times=1, when=lambda world: True):
        """Un tir de gardien pendant un pas : la santé lue baisse et le pas reste incertain."""
        left, tick = [times], self.world._tick

        def hurt():
            tick()
            if left[0] and when(self.world):
                left[0] -= 1
                self.world.health = health
        self.world._tick = hurt

    def test_a_shot_under_water_does_not_end_the_trip(self):
        self.start(seconds=400.0)
        self.shot(14, when=lambda world: world.head_under)
        found = self.ends_with("succeeded", "collected", MONUMENT)
        self.assertEqual(found["trips"], 1)
        self.ashore()

    def test_the_same_shot_ends_the_trip_when_no_guardian_is_expected(self):
        self.start(seconds=400.0)
        self.shot(14, when=lambda world: world.head_under)
        self.assertGreater(self.ends_with("succeeded", "collected")["trips"], 1)

    def test_a_shot_that_leaves_less_than_twelve_points_ends_the_goal(self):
        self.start(seconds=400.0)
        self.shot(11, when=lambda world: world.head_under)
        report = run_monument_goal(self.env, MONUMENT)
        self.assertEqual((report.status, self.pressed("attack")), ("blocked", []), report.evidence)
        self.ashore()

    def test_a_shot_at_the_entry_is_reread_then_the_goal_goes_on(self):
        self.start(seconds=400.0)
        self.shot(15, when=lambda world: world.in_water and not world.head_under)
        found = self.ends_with("succeeded", "collected", MONUMENT)
        self.assertEqual(found["hurt"], 1)
        self.ashore()

    def test_a_look_cut_by_a_shot_is_done_again(self):
        """Vu en jeu : les cases du balayage coupé passaient pour regardées, le but s'arrêtait ``unseen_on_path``."""
        self.start(seconds=400.0)
        run = MonumentRun(parse_monument_goal(MONUMENT, CONFIG), self.env)
        run.aimed.add(STAND)
        run.water_looks, run.around, run.phase = 1, True, "prepare"
        run.trip.wet = False
        stop = _Stop("uncertain", "damage_taken", step="scan_area")
        self.assertTrue(run._bears(stop))
        self.assertEqual((run.aimed, run.water_looks, run.around, run.phase, run.hurt),
                         (set(), 0, False, "approach", 1))
        self.world.health = 11
        self.assertFalse(run._bears(stop))


class PushTests(RaidCase):
    def test_the_water_where_a_guardian_can_push_is_looked_at_once_in_full(self):
        """Vu en jeu : poussé d'un bloc et demi vers le haut et deux cases en arrière, tête dans une eau inconnue."""
        terrain, fluids = TerrainMap(), FluidMap()
        aims = push_doubts(terrain, fluids, (5, 60, 0), (0.5, 64.0, 0.5), 16)
        self.assertTrue(0 < len(aims) <= 16)
        eye, known = eye_position((0.5, 64.0, 0.5)), set()
        for cell in aims:
            known.update(crossed_to(eye, *aim_angles((0.5, 64.0, 0.5), cell, 0.0), cell))
        for dy in range(3):  # la colonne de la place d'abord
            self.assertIn((5, 60 + dy, 0), known)

    def test_a_wall_hides_the_cells_behind_it(self):
        terrain, fluids = TerrainMap(), FluidMap()
        for y in range(55, 70):
            for z in range(-9, 10):
                terrain.placed((2, y, z), STONE, 1.0)
        self.assertEqual(push_doubts(terrain, fluids, (5, 60, 0), (0.5, 64.0, 0.5), 16), ())


    def test_a_pushed_player_comes_back_to_the_place_before_looking_for_the_guardian(self):
        """Vu en jeu : les épines reculent le joueur de deux blocs, la cible est alors hors de portée."""
        guardian = Creature(GUARDIAN, yaw=AWAY)
        self.start(seconds=400.0, creatures=[guardian])

        def spines(world):
            if len(world.strikes) == 1:
                world.position = [world.position[0] - 1.6, *world.position[1:]]
        self.world.on_strike = spines
        seen = type(self.world).seen

        def near(world=self.world):
            return seen(world) if world.position[0] > STAND[0] - 0.2 else None
        self.world.seen = near
        fight, = self.ends_with("succeeded", "collected", MONUMENT)["fights"]
        self.assertEqual((fight["status"], fight["hits"]), ("gone", 2))


class BreakTests(RaidCase):
    def test_a_fatigue_seen_or_unknown_refuses_the_break_and_leads_back(self):
        for seen, code in ((True, "mining_fatigue"), (None, "fatigue_unknown")):
            with self.subTest(code):
                self.start()
                self.fatigue = lambda seen=seen: seen
                found = self.ends_with("blocked", code)
                self.assertEqual((self.pressed("attack"), found["broken"], found["trips"]), ([], [], 1))
                self.ashore()

    def held(self):
        """Durée du seul appui sur « Attaquer »."""
        (down,), (up,) = ([at for at, name, state in self.keys if name == "attack" and state is wanted]
                          for wanted in (True, False))
        return up - down

    def test_a_fatigue_that_appears_during_the_press_releases_it(self):
        self.start(break_after=99.0)
        self.fatigue = lambda: self.world.attacking
        self.ends_with("blocked", "mining_fatigue")
        self.assertLess(self.held(), 0.3)
        self.ashore()

    def test_a_block_that_does_not_break_is_released_at_the_bound_and_never_pressed_again(self):
        self.start(break_after=99.0)
        self.ends_with("blocked", "timeout")
        self.assertLess(self.held(), 6.5)  # délai prudent de 6 s, jamais prolongé
        self.ashore()

    def test_a_press_longer_than_the_announced_stay_is_refused(self):
        self.start()
        key = self.control._client_version() or "unknown", PRISMARINE, PICKAXE
        self.control.wet_breaks.record(key, 7.0)  # appui d'au plus 11 s : ``break_block`` seul l'admettrait
        self.ends_with("blocked", "break_too_long")
        self.assertEqual(self.pressed("attack"), [])
        self.assertIsNone(self.control.press_bound)

    def test_an_effect_lost_during_a_break_is_seen_right_after_it(self):
        self.start()
        self.world.on_press = self.lose
        found = self.ends_with("blocked", "effect_absent")
        self.assertEqual((found["broken"], len(self.pressed("attack"))), ([list(TOP)], 1))
        self.assertEqual(self.report.produced, ({"item": PRISMARINE, "count": 1},))
        self.assertEqual(self.world.health, 20)
        self.ashore()

    def test_health_lost_during_a_break_leads_back_before_the_next_one(self):
        self.start()
        self.world.on_press = lambda world: setattr(world, "health", 10)
        found = self.ends_with("blocked", "low_health", {**QUIET, "seconds": 240})
        self.assertEqual((found["broken"], len(self.pressed("attack"))), ([list(TOP)], 1))
        self.assertFalse(self.world.head_under)

    def test_a_break_without_a_proof_is_never_sent_again(self):
        self.start()
        self.world.on_press = lambda world: setattr(self.observer, "broken", Uncertain("lecture perdue"))
        found = self.ends_with("uncertain", "break_unproven")
        self.assertEqual((found["unproven"], found["broken"], len(self.pressed("attack"))), ([list(TOP)], [], 1))
        self.ashore()

    def test_broken_blocks_that_are_not_in_the_inventory_are_not_a_success(self):
        self.start()
        self.world.picked = False
        self.ends_with("blocked", "gain_unproven")
        self.assertEqual(self.report.missing, ({"item": PRISMARINE, "count": 2},))
        self.ashore()


class TiredTests(RaidCase):
    def test_a_fatigue_shown_before_the_dive_refuses_it(self):
        self.start()
        with unittest.mock.patch("runtime.screen_monument.look_fatigue", lambda control: True):
            found = self.ends_with("blocked", "mining_fatigue")
        self.assertEqual((found["broken"], self.pressed("sneak")), ([], []))
        self.ashore()


class SkimTests(unittest.TestCase):
    """Passe en surface après un objet remonté, eau entièrement vue."""

    def run_of(self, hidden=(), caught_at=None, lost=1):
        world = CaveWorld(fx.FakeClock(), {(x, y, z) for x in range(100, 109) for y in (62, 63, 64)
                                           for z in range(96, 105)},
                          {(x, y, z) for x in range(97, 109) for y in range(65, 69) for z in range(96, 105)},
                          (99.5, 65.0, 100.5), codes={})
        terrain, fluids = world.maps()
        for x, z in hidden:
            fluids.cells.pop((x, 64, z))
        self.at, self.legs, self.scans = [99.5, 65.0, 100.5], [], []
        empty = PlayerReading("full", (None,) * PLAYER_SLOTS)

        def bar(source):
            found = (False,) if caught_at is not None and len(self.legs) >= caught_at else (None,)
            return PlayerReading("hotbar", found + (None,) * 8 + (False,) * 27)
        env = SimpleNamespace(terrain=terrain, fluids=fluids, config=CONFIG, read_player=bar, now=lambda: 0.0)
        run = MonumentRun(parse_monument_goal(QUIET, CONFIG), env)
        run.read, run.stock, run.broken = lambda what: what(), empty, {(104, 63, 100)}
        run.lost = lost
        run._reading = lambda: SimpleNamespace(position=tuple(self.at))
        run.act = lambda name, args: self.scans.append(args["targets"])

        def propose(name, args):
            x, z = args["to"]
            self.at[:] = x + 0.5, 64.2, z + 0.5
            if name == "swim_segment":
                self.legs.append((x, z))
            return SimpleNamespace(status="confirmed"), {}
        run.trip = SimpleNamespace(_propose=propose, cut=False, _missed=self.fail)
        run._skim()
        self.assertEqual(run.phase, "approach")

    def test_it_swims_over_the_broken_block_then_all_around(self):
        self.run_of()
        self.assertEqual(self.scans, [])
        self.assertEqual(self.legs, [(104, 100), (104, 98), (106, 98), (106, 102), (102, 102), (102, 98)])

    def test_it_stops_as_soon_as_the_hotbar_shows_something_new(self):
        self.run_of(caught_at=2)
        self.assertEqual(self.legs, [(104, 100), (104, 98)])
        self.run_of(caught_at=2, lost=2)  # il en manque un autre : tour entier
        self.assertEqual(len(self.legs), 6)

    def test_unseen_water_is_looked_at_from_the_bank_and_never_swum(self):
        self.run_of(hidden=((105, 98),))
        self.assertEqual([len(targets) for targets in self.scans], [1, 1])
        self.assertEqual(self.scans[1], [[105, 64, 98]])
        self.assertIn((106, 98), self.legs)  # rejoint par l'eau vue
        self.assertNotIn((105, 98), self.legs)


class InterruptionTests(RaidCase):
    def test_nothing_is_pressed_after_a_stop_or_a_lost_focus(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            for creatures, goal in (((), QUIET), ((Creature(GUARDIAN, yaw=AWAY),), MONUMENT)):
                with self.subTest(code=code, fight=bool(creatures)):
                    self.start(creatures=creatures)

                    def cut(world, attribute=attribute):
                        self.cut = len(self.keys)
                        setattr(self.desktop, attribute, self.clock())
                    self.world.on_press = self.world.on_strike = cut
                    found = self.ends_with("uncertain", "effect_unverified", goal)
                    self.assertEqual(found["code"], code)
                    self.assertEqual([key for _, key, down in self.keys[self.cut:] if down], [])


class EngineTests(RaidCase):
    ARGS = {"to": list(STAND), "targets": [list(TOP)], "blocks": [PRISMARINE], "guardians": False}

    def refused(self, internal=True, **changes):
        self.start()
        result = self.engine.propose("raid_monument", {**self.ARGS, **changes}, self.engine.observe(),
                                     internal=internal)
        self.assertEqual((result["status"], self.keys), ("refused", []), result)
        return result["reason"]

    def test_it_is_internal_and_changes_the_inventory(self):
        self.assertNotIn("raid_monument", RULES)
        self.assertIn("raid_monument", INTERNAL_QUALIFIED)
        self.assertNotIn("raid_monument", INVENTORY_NEUTRAL)
        self.refused(internal=False)

    def test_the_engine_keeps_the_zone_and_the_permission_of_each_block(self):
        self.assertIn("block_not_allowed", self.refused(blocks=[STONE]))
        self.assertIn("identifiant", self.refused(blocks=[PRISMARINE] * 2))
        self.assertIn("zone", self.refused(to=[200, 63, 100]))
        self.refused(targets=[])


if __name__ == "__main__":
    unittest.main()
