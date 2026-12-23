"""Boire une potion tenue, lire effets et équipement (SUB-01, SUB-02) : ``minecraftia.potions``,
``runtime.screen_potion`` et le moteur. **En simulation** : inventaire dessiné puis lu par le vrai lecteur, bureau,
horloge et jeu simulés ; aucune fenêtre Minecraft, aucune entrée réelle."""

import dataclasses
import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED
from runtime.screen_potion import _aim_refusal

import crafting_fixtures as cf
import effect_fixtures as ef
import screen_fixtures as fx
from minecraftia import potions
from minecraftia.effects import CONDUIT_POWER, FIRE_RESISTANCE, NIGHT_VISION, WATER_BREATHING, EffectSprites
from minecraftia.engine import POTION_ACTIONS, POTION_SUCCESS, RULES, Engine
from minecraftia.potions import (
    BOOTS_SLOT,
    DRINK_SECONDS,
    HELMET_SLOT,
    drink_refusal,
    enchantments,
    potion_kinds,
    prove_drink,
    read_tooltip_lines,
)
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_icons import TOOLTIP_STYLE
from minecraftia.screen_profile import MOUSE_CODE_BASE
from minecraftia.screen_text import TemplateGlyphReader
from minecraftia.state import Config
from test_screen_hover import draw_multiline_tooltip, draw_tooltip, palette

CONFIG = Config.load(ROOT / "config.example.json")  # coordonnées fictives
INVENTORY_KEY, ESCAPE, USE = 0x12, 0x01, MOUSE_CODE_BASE + 1
HELD = 37  # première case de la barre rapide dans le menu
WATER_POTION, NIGHT_POTION, SPLASH = ("Potion of Water Breathing", "Potion of Night Vision",
                                      "Splash Potion of Water Breathing")
LANG = {"item.minecraft.potion.effect.water_breathing": WATER_POTION,
        "item.minecraft.potion.effect.night_vision": NIGHT_POTION,
        "item.minecraft.potion.effect.swiftness": "Potion of Swiftness",
        "item.minecraft.splash_potion.effect.water_breathing": SPLASH,
        "item.minecraft.glass_bottle": "Glass Bottle",
        "enchantment.minecraft.respiration": "Respiration", "enchantment.minecraft.aqua_affinity": "Aqua Affinity",
        "enchantment.minecraft.depth_strider": "Depth Strider",
        "enchantment.level.1": "I", "enchantment.level.2": "II", "enchantment.level.3": "III"}
STONE_VIEW = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                       target_type="minecraft:stone")


class NameTests(unittest.TestCase):
    def test_only_a_name_that_belongs_to_one_drinkable_potion_counts(self):
        self.assertEqual(potion_kinds(LANG), {WATER_POTION: WATER_BREATHING, NIGHT_POTION: NIGHT_VISION})
        same = {**LANG, "item.minecraft.splash_potion.effect.water_breathing": WATER_POTION}
        self.assertEqual(potion_kinds(same), {NIGHT_POTION: NIGHT_VISION})
        self.assertEqual(potion_kinds({}), {})

    def test_enchantments_are_exact_lines_of_the_right_piece(self):
        lines = ("Turtle Shell", "", "Respiration III", "Aqua Affinity", "Depth Strider II", None)
        self.assertEqual(enchantments(lines, HELMET_SLOT, LANG), {"respiration": 3, "aqua_affinity": 1})
        self.assertEqual(enchantments(lines, BOOTS_SLOT, LANG), {"depth_strider": 2})
        for doubtful in (("Respiration III",), ("Shell", "Respiration IV"), ("Shell", "respiration III"),
                         ("Shell", None), ("Shell", "Respiration I", "Respiration II"), None):
            with self.subTest(doubtful):
                self.assertEqual(enchantments(doubtful, HELMET_SLOT, LANG), {})
        self.assertEqual(enchantments(lines, HELMET_SLOT, {}), {})
        self.assertEqual(enchantments(lines, HELD, LANG), {})


class TooltipTests(unittest.TestCase):
    CURSOR = (300, 200)

    def read(self, canvas):
        reader = TemplateGlyphReader(fx.fictive_font(), 2, style=TOOLTIP_STYLE)
        return read_tooltip_lines(canvas.freeze(), self.CURSOR, reader, captured_at=1.0)

    def test_every_line_is_read_or_known_as_unread(self):
        canvas, at = fx.Canvas(1280, 720), (324, 176)
        lines = ("Turtle Shell", "Respiration III", "", "Aqua Affinity")
        draw_multiline_tooltip(canvas, lines, *at, 2, colors={0: palette("aqua"), 1: palette("gray"),
                                                              3: palette("gray")})
        self.assertEqual(self.read(canvas), lines)
        pitch = fx.GLYPH_H + 2
        canvas.rect(at[0] + 12, at[1] + (pitch * 1 + 2) * 2, 6, 14, (27, 12, 27))  # moitié d'un glyphe effacée
        self.assertEqual(self.read(canvas), ("Turtle Shell", None, "", "Aqua Affinity"))

    def test_a_single_line_or_no_tooltip(self):
        canvas = fx.Canvas(1280, 720)
        self.assertIsNone(self.read(canvas))
        draw_tooltip(canvas, WATER_POTION, 324, 176, 2)
        self.assertEqual(self.read(canvas), (WATER_POTION,))


class DecisionTests(unittest.TestCase):
    KINDS = potion_kinds(LANG)

    def refusal(self, *, effect=WATER_BREATHING, seconds=60, effects=None, title=WATER_POTION):
        return drink_refusal(effect, seconds, effects={} if effects is None else effects, title=title,
                             kinds=self.KINDS)

    def test_a_potion_is_drunk_only_when_needed_and_known(self):
        self.assertIsNone(self.refusal())
        self.assertIsNone(self.refusal(effects={WATER_BREATHING: 69}))
        self.assertEqual(self.refusal(effects={WATER_BREATHING: 70}), "potion_not_needed")
        self.assertIsNone(self.refusal(effects={NIGHT_VISION: 400}))
        self.assertEqual(self.refusal(title=None), "potion_unread")
        self.assertEqual(self.refusal(title=NIGHT_POTION), "potion_mismatch")
        for title in (SPLASH, "Glass Bottle", "Potion of Swiftness", ""):
            self.assertEqual(self.refusal(title=title), "not_a_potion")
        self.assertEqual(self.refusal(effect=CONDUIT_POWER), "effect_unknown")
        self.assertEqual(drink_refusal(WATER_BREATHING, 60, effects=None, title=WATER_POTION, kinds=self.KINDS),
                         "effects_unread")

    def test_only_the_two_proofs_together_are_a_success(self):
        def prove(after, title, before=None):
            return prove_drink(WATER_BREATHING, before=before or {}, after=after, elapsed=5.0,
                               title_before=WATER_POTION, title_after=title)
        full, old = {WATER_BREATHING: 180}, {WATER_BREATHING: 30}
        self.assertEqual(prove(full, "Glass Bottle")[0], "drunk")
        self.assertEqual(prove(full, "")[0], "drunk")
        self.assertEqual(prove(full, WATER_POTION), ("uncertain", "held_unchanged"))
        self.assertEqual(prove({}, "Glass Bottle"), ("uncertain", "effect_not_read"))
        self.assertEqual(prove({}, WATER_POTION), ("failed", "effect_absent"))
        self.assertEqual(prove(None, "Glass Bottle"), ("uncertain", "effects_unread"))
        self.assertEqual(prove(full, None), ("uncertain", "held_unread"))
        self.assertEqual(prove({WATER_BREATHING: 25}, WATER_POTION, old)[0], "failed")  # l'effet a seulement vieilli
        self.assertEqual(prove(full, "Glass Bottle", old)[0], "drunk")


class AimTests(unittest.TestCase):
    """Ce que la visée permet : rien de lu n'est jamais dit interactif, rien d'inconnu n'est jamais permis."""

    CELL = (102, 65, 100)
    UNREAD = SimpleNamespace(ok=False, value=None)

    @staticmethod
    def read(value):
        return SimpleNamespace(ok=True, value=value)

    def judge(self, name=None, *, block=None, kind=None, entity=None, seen=None):
        """``name`` : identifiant de la lecture réduite (``None`` : illisible) ; ``seen`` : bloc qu'elle lit."""
        track = SimpleNamespace(usable=True, target_block=self.read(seen or self.CELL),
                                target_id=self.UNREAD if name is None else self.read(name))
        control = SimpleNamespace(_tracker=SimpleNamespace(layout=object(), read=lambda: track))
        return _aim_refusal(control, SimpleNamespace(target_block=block or self.read(self.CELL),
                                                     target_type=kind or self.read(None),
                                                     target_entity=entity or self.read(None)))

    def test_nothing_or_an_ordinary_block_is_allowed(self):
        self.assertIsNone(self.judge(block=self.read(None)))
        for name in ("minecraft:stone", "minecraft:grass_block", "minecraft:sand"):
            self.assertIsNone(self.judge(name))

    def test_what_is_not_read_is_never_called_interactive(self):
        for options in ({"block": self.UNREAD}, {"entity": self.UNREAD}, {"kind": self.UNREAD}, {},
                        {"name": "minecraft:stone", "seen": (102, 65, 101)}):
            with self.subTest(options):
                self.assertEqual(self.judge(**options), "target_unread")

    def test_what_reacts_or_might_react_is_refused(self):
        for kind in ("chest", "crafting_table", "furnace", "bed"):
            self.assertEqual(self.judge("minecraft:stone", kind=self.read(kind)), "target_interactive")
        for name in ("minecraft:barrel", "minecraft:oak_door", "minecraft:lever", "minecraft:trapped_chest"):
            self.assertEqual(self.judge(name), "target_interactive")
        self.assertEqual(self.judge("minecraft:stone", entity=self.read("minecraft:villager")), "target_interactive")
        for name in ("minecraft:lectern", "minecraft:oak_sign", "minecraft:repeater", "autre:machine"):
            self.assertEqual(self.judge(name), "target_doubtful")


class PotionCase(unittest.TestCase):
    """Banc : vue de jeu, inventaire ouvert par sa touche, infobulles et panneau d'effets dessinés, potion bue après
    1,6 s de « utiliser ». ``gives`` : l'effet vient ; ``empties`` : l'objet tenu change."""

    def build(self, *, title=WATER_POTION, effects=None, spec=STONE_VIEW, gives=True, empties=True, slots=None):
        inventory = {HELD: ("minecraft:potion", 1), **(slots or {})}
        self.control, self.source, _, self.desktop, self.log = cf.build_bench("inventory", inventory=inventory)
        self.clock = self.control.inputs.clock
        self.source.spec, self.source.world = spec, True
        self.tips = {HELD: (title,)} if title is not None else {}
        self.ends = {name: self.clock() + seconds for name, seconds in (effects or {}).items()}
        self.gives, self.empties, self.used_at, self.drunk, self.images = gives, empties, None, False, {}
        self.keys, self.on_use, self.on_open = [], None, None
        plain = self.source.fixture
        self.source.fixture = lambda: self.scene(plain)

        def grab_band(top, height):
            captured, row = self.source.grab(), 1280 * 3
            return SimpleNamespace(captured_at=captured.captured_at, seq=captured.seq, frame=fx.FakeFrame(
                1280, height, captured.frame.rgb[top * row:(top + height) * row]))
        self.source.grab_band = grab_band
        self.desktop.on_input = self.react
        control = self.control
        control.observer.names_loader = lambda language: LANG
        control.effect_icons, control.internal = ef.sprites(), frozenset(POTION_ACTIONS)
        # Lecture réduite simulée : elle seule donne l'identifiant du bloc visé (la complète n'en garde que les
        # stations). ``self.aimed`` : identifiant lu, ``None`` s'il est illisible.
        self.aimed = None if spec.target is None else spec.target_type

        def field(value):
            return SimpleNamespace(ok=value is not None, value=value)
        control._tracker = SimpleNamespace(layout=None, read=lambda: SimpleNamespace(
            usable=True, position=field((100.5, 65.0, 100.5)), target_block=field(spec.target),
            target_id=field(self.aimed)))
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs

    # -- jeu simulé ----------------------------------------------------------------------------------------------------

    def drink(self):
        if self.used_at is None or self.drunk or self.clock() - self.used_at < 1.6:
            return
        self.drunk = True
        if self.gives:
            self.ends[WATER_BREATHING] = self.clock() + 180
        if self.empties:
            self.source.slots[HELD], self.tips[HELD] = ("minecraft:glass_bottle", 1), ("Glass Bottle",)

    def react(self, event):
        if event[0] == "point":
            self.source.cursor = CursorState(True, (event[1], event[2]))
        elif event[0] == "button" and event[1] == USE:
            self.drink()
            self.used_at = self.clock() if event[2] else None
            if event[2] and self.on_use is not None:
                self.on_use()
        elif event[0] == "key" and event[2] is True:
            self.keys.append(event[1])
            self.source.world = event[1] == ESCAPE
            if event[1] == INVENTORY_KEY and self.on_open is not None:
                self.on_open(self.keys.count(INVENTORY_KEY))

    def scene(self, plain):
        self.drink()
        base, source = plain(), self.source
        left = {name: end - self.clock() for name, end in self.ends.items() if end > self.clock()}
        hovered = None if source.world else source.hovered()
        tip = self.tips.get(hovered)
        shown = (tuple(name for name, seconds in left.items() if seconds > 10) if source.world
                 else tuple((name, ef.clock_text(seconds)) for name, seconds in left.items()))
        if not shown and tip is None:
            return base
        key = id(base), shown, tip, source.cursor.client_xy if tip else None
        if key not in self.images:
            canvas = fx.Canvas(1280, 720)
            canvas.pixels = bytearray(base.frame.rgb)
            if source.world:
                ef.draw_hud(canvas, shown)
            else:
                ef.draw_panel(canvas, base.rects["gui"], shown)
            if tip is not None:
                x, y = source.cursor.client_xy
                if len(tip) == 1:
                    draw_tooltip(canvas, tip[0], x + 24, y - 24, 2)
                else:
                    draw_multiline_tooltip(canvas, tip, x + 24, y - 24, 2)
            self.images[key] = dataclasses.replace(base, frame=canvas.freeze())
        return self.images[key]

    # -- demandes ------------------------------------------------------------------------------------------------------

    def ask(self, name="drink_potion", internal=True, **args):
        if name == "drink_potion":
            args = {"effect": WATER_BREATHING, "seconds": 60, **args}
        return self.engine.propose(name, args, self.engine.observe(), internal=internal)

    def uses(self):
        return [event[2] for event in self.log if event[0] == "button"]

    def inputs(self):
        return [event for event in self.log if event[0] in ("key", "button", "move", "point")]

    def released(self):
        self.assertEqual(self.desktop.down, set())


class DrinkTests(PotionCase):
    def test_a_held_potion_is_drunk_once_and_proven_by_the_effect_and_the_hand(self):
        self.build()
        result = self.ask()
        self.assertEqual((result["status"], result["potion"]["status"]), ("confirmed", "drunk"), result)
        self.assertEqual(self.uses(), [True, False])
        self.assertEqual(self.keys, [INVENTORY_KEY, ESCAPE, INVENTORY_KEY, ESCAPE])
        self.assertGreater(result["potion"]["effects"][WATER_BREATHING], 170)
        self.assertGreaterEqual(result["potion"]["duration"], 1.6)
        self.assertLess(result["potion"]["duration"], DRINK_SECONDS)  # relâchée dès l'icône vue
        self.assertIsNone(self.engine.pending)
        self.released()
        now = self.clock()
        self.control.effects.note_icons({WATER_BREATHING}, now)
        self.assertGreater(self.control.effects.deadline(WATER_BREATHING, now), now + 150)

    def test_an_effect_too_short_is_prolonged_by_a_bounded_hold(self):
        self.build(effects={WATER_BREATHING: 40})
        result = self.ask()
        self.assertEqual(result["potion"]["status"], "drunk", result)
        self.assertLess(result["potion"]["duration"], DRINK_SECONDS + 0.2)
        self.assertEqual(self.uses(), [True, False])

    def refused(self, code, *, keys=(INVENTORY_KEY, ESCAPE), **options):
        self.build(**options)
        result = self.ask()
        self.assertEqual((result["status"], result.get("detail_code")), ("refused", code), result)
        self.assertEqual((result["potion"]["status"], result["potion"]["reason"], result["potion"]["pressed"]),
                         ("refused", code, False), result)
        self.assertEqual((self.uses(), tuple(self.keys)), ([], keys))
        self.assertIsNone(self.engine.pending)
        self.assertTrue(self.source.world)
        self.released()

    def test_a_potion_that_is_not_needed_not_held_or_not_read_is_not_drunk(self):
        self.refused("potion_not_needed", effects={WATER_BREATHING: 200})
        self.refused("potion_mismatch", title=NIGHT_POTION)
        self.refused("not_a_potion", title=SPLASH)
        self.refused("potion_unread", title=None)
        self.refused("not_a_potion", slots={HELD: None})

    def test_effects_that_cannot_be_read_forbid_drinking(self):
        self.build()
        self.control.effect_icons = EffectSprites()
        result = self.ask()
        self.assertEqual((result["status"], result.get("detail_code")), ("refused", "effects_unread"), result)
        self.assertEqual(self.uses(), [])

    def test_a_block_that_would_react_to_the_click_is_refused_before_any_input(self):
        chest = dataclasses.replace(STONE_VIEW, target_type="minecraft:chest",
                                    target_props=("facing: east", "type: single"))
        self.refused("target_interactive", keys=(), spec=chest)
        self.assertEqual(self.inputs(), [])
        # La lecture complète ne nomme pas un tonneau : seul son identifiant, lu à part, l'interdit.
        self.refused("target_interactive", keys=(), spec=dataclasses.replace(STONE_VIEW,
                                                                             target_type="minecraft:barrel"))
        self.assertEqual(self.inputs(), [])

    def test_nothing_aimed_at_is_allowed(self):
        self.build(spec=dataclasses.replace(STONE_VIEW, target=None))
        result = self.ask()
        self.assertEqual((result["status"], result["potion"]["status"]), ("confirmed", "drunk"), result)

    def test_a_target_that_is_not_read_is_refused_with_its_own_reason(self):
        self.build()
        self.aimed = None
        result = self.ask()
        self.assertEqual((result["status"], result.get("detail_code")), ("refused", "target_unread"), result)
        self.assertEqual((result["potion"]["status"], result["potion"]["reason"]), ("refused", "target_unread"))
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(self.engine.pending)

    def test_a_potion_without_any_effect_is_a_known_failure(self):
        self.build(gives=False, empties=False)
        result = self.ask()
        self.assertEqual((result["status"], result["code"], result["potion"]["reason"]),
                         ("failed", "action_failed", "effect_absent"), result)
        self.assertEqual(self.uses(), [True, False])
        self.assertIsNone(self.engine.pending)

    def test_a_single_proof_stays_uncertain_then_is_closed_without_any_input(self):
        for options, reason in (({"empties": False}, "held_unchanged"), ({"gives": False}, "effect_not_read")):
            with self.subTest(reason):
                self.build(**options)
                result = self.ask()
                self.assertEqual((result["status"], result["potion"]["reason"]), ("uncertain", reason), result)
                self.assertIsNotNone(self.engine.pending)
                count = len(self.inputs())
                result = self.engine.reconcile()
                self.assertEqual((result["status"], result["potion"]["status"]), ("failed", "unknown"), result)
                self.assertEqual(len(self.inputs()), count)
                self.assertIsNone(self.engine.pending)

    def test_it_is_internal_only(self):
        self.build()
        self.assertEqual(self.ask(internal=False)["status"], "refused")
        self.assertEqual(self.inputs(), [])
        self.assertTrue(POTION_ACTIONS.isdisjoint(RULES))
        self.assertLessEqual(POTION_ACTIONS, set(INTERNAL_QUALIFIED))
        self.assertEqual((POTION_ACTIONS, POTION_SUCCESS),
                         (set(potions.POTION_CAPABILITIES), potions.POTION_SUCCESS))


class InterruptionTests(PotionCase):
    """Arrêt d'urgence et focus perdu : la touche est relâchée, rien d'autre n'est envoyé."""

    def after(self, at):
        return [event for event in self.inputs()[at:] if len(event) < 3 or event[2] is not False]

    def test_while_drinking(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "effect_unverified")):
            with self.subTest(attribute):
                self.build()

                def cut(attribute=attribute):
                    self.count = len(self.inputs())
                    setattr(self.desktop, attribute, self.clock() + 0.5)
                self.on_use = cut
                result = self.ask()
                self.assertEqual((result["status"], result["code"]), ("uncertain", code), result)
                self.assertEqual(result["potion"]["status"], "interrupted")
                self.assertEqual(self.after(self.count), [])
                self.assertEqual(self.uses(), [True, False])
                self.released()
                self.desktop.stop_at = self.desktop.lost_focus_at = None
                self.desktop.stop_file = False
                result = self.engine.reconcile()  # relecture seule : jamais une réussite supposée
                self.assertEqual((result["status"], result["potion"]["status"]), ("failed", "unknown"), result)
                self.assertEqual(self.after(self.count), [])

    def test_while_the_inventory_is_open(self):
        for visit in (1, 2):
            for attribute in ("stop_at", "lost_focus_at"):
                with self.subTest(visit=visit, attribute=attribute):
                    self.build()

                    def cut(opened, visit=visit, attribute=attribute):
                        if opened == visit:
                            self.count = len(self.inputs())
                            setattr(self.desktop, attribute, self.clock() + 0.15)
                    self.on_open = cut
                    result = self.ask()
                    self.assertEqual(result["status"], "uncertain", result)
                    self.assertEqual(self.after(self.count), [])  # ni pointeur, ni Échap, ni « utiliser »
                    self.assertEqual(self.uses(), [True, False] * (visit - 1))
                    self.released()

    def test_before_any_input(self):
        for attribute in ("stop_at", "lost_focus_at"):
            with self.subTest(attribute):
                self.build()
                state = self.engine.observe()
                setattr(self.desktop, attribute, self.clock())
                result = self.engine.propose("drink_potion", {"effect": WATER_BREATHING, "seconds": 60}, state,
                                             internal=True)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(self.inputs(), [])
                self.assertIsNone(self.engine.pending)


class ReadTests(PotionCase):
    GEAR = {HELMET_SLOT: ("minecraft:turtle_helmet", 1), BOOTS_SLOT: ("minecraft:diamond_boots", 1)}

    def test_effects_and_enchantments_are_read_without_drinking(self):
        self.build(effects={WATER_BREATHING: 90, FIRE_RESISTANCE: 200}, slots=self.GEAR)
        self.tips[HELMET_SLOT] = ("Turtle Shell", "Respiration III", "Aqua Affinity")
        self.tips[BOOTS_SLOT] = ("Diamond Boots", "Depth Strider II")
        result = self.ask("read_effects")
        self.assertEqual((result["status"], result["potion"]["status"]), ("confirmed", "read"), result)
        self.assertEqual(result["potion"]["gear"], {"helmet": {"respiration": 3, "aqua_affinity": 1},
                                                    "boots": {"depth_strider": 2}})
        self.assertEqual(set(result["potion"]["effects"]), {WATER_BREATHING, FIRE_RESISTANCE})
        self.assertAlmostEqual(result["potion"]["effects"][WATER_BREATHING], 89, delta=2)
        self.assertEqual((self.uses(), self.keys), ([], [INVENTORY_KEY, ESCAPE]))

    def test_an_enchantment_not_read_is_not_counted(self):
        self.build(slots=self.GEAR)
        self.tips[HELMET_SLOT] = ("Turtle Shell",)
        result = self.ask("read_effects")
        self.assertEqual(result["potion"]["gear"], {"helmet": {}, "boots": {}}, result)
        self.assertEqual(result["potion"]["effects"], {})


if __name__ == "__main__":
    unittest.main()
