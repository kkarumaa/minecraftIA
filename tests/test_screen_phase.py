import sys
import unittest
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.client_files import read_png

import screen_fixtures as fx
from minecraftia.screen_contracts import CapturedFrame, CursorState, WindowIdentity
from minecraftia.screen_menus import read_interface
from minecraftia.screen_observation import Field, Interface, Quality, Source, phase_for_tick
from minecraftia.screen_phase import OVERWORLD, WAKE_CONFIRM, PhaseMemory, PhaseSample, read_phase, visual_phase
from minecraftia.screen_profile import ClientProfile

CONTEXT = ("session-0", "profil", OVERWORLD)
BED = (100, 65, 103)
NEAR_BED = (100.5, 65.0, 102.5)
AWAKE = (100.5, 65.0, 102.0)  # à côté du lit après le réveil


class PhaseTests(unittest.TestCase):
    def setUp(self):
        frame = fx.Canvas(320, 240).freeze()
        self.fixture = fx.Fixture("phase", frame, 1)
        self.scene = {key: fx.with_sky(self.fixture, key) for key in ("jour", "nuit", None)}
        self.seq = 0
        self.memory = PhaseMemory()

    def sample(self, at, interface, sky, **changes):
        self.seq += 1
        marker = changes.pop("marker", self.seq)
        scene = self.scene[sky]
        # Le marqueur simule une animation ; son pixel reste hors de la zone lue.
        frame = replace(scene, frame=replace(scene.frame, rgb=scene.frame.rgb[:-1] + bytes([marker % 256])))
        capture = fx.captured(frame, self.seq, at, win=changes.pop("win", None))
        return PhaseSample(capture, interface, **{"dimension": OVERWORLD, "position": NEAR_BED, "bed": BED, **changes})

    def burst(self, at, interface, sky=None, *, valid=True, context=CONTEXT, first_sky=None, first_interface=None,
              last_changes=None, **changes):
        first = self.sample(at, first_interface or interface, sky if first_sky is None else first_sky, **changes)
        last = self.sample(at + 0.04, interface, sky, **{**changes, **(last_changes or {})})
        phase, tick, self.memory = read_phase(self.memory, first, last, context=context, valid=valid)
        return phase, tick

    def sleep_sequence(self):
        self.burst(100, Interface.WORLD, "nuit")
        for offset in range(1, 12):
            self.burst(100 + offset / 2, Interface.BED)

    def wake(self):
        self.sleep_sequence()
        phase, day_tick = self.burst(106, Interface.WORLD, "jour")
        self.assertEqual((phase.value, day_tick.value), ("jour", 0))
        self.assertEqual((phase.source, day_tick.source), (Source.DERIVED, Source.DERIVED))
        return phase, day_tick

    def real_sleep(self, *, entry_sky="nuit", bed_seconds=4.2, leave_mixed=True, masked=None, awake=AWAKE):
        """Cycle observé en jeu (1.20.6) : rafales toutes les 0,5 s, écran du lit de 4,2 s, trame de fondu sombre
        sans interface, aube sans ciel décidable pendant ~1 s, puis ciel de jour."""
        hidden = {} if masked is None else {"position": None, **masked}  # F3 recouvert par l'historique du chat
        # le lecteur déduit le contexte de la dimension lue : inconnue quand F3 est masqué
        bed_context = CONTEXT[:2] + (None,) if "dimension" in hidden and hidden["dimension"] is None else CONTEXT
        self.burst(100, Interface.WORLD, entry_sky)
        # entrée au lit au milieu d'une rafale
        self.burst(100.5, Interface.BED, first_interface=Interface.WORLD, first_sky=entry_sky, last_changes=hidden,
                   context=bed_context)
        at = 101.0
        while at + 0.5 <= 100.5 + bed_seconds:
            self.burst(at, Interface.BED, context=bed_context, **hidden)
            at += 0.5
        if leave_mixed:
            self.burst(at, Interface.WORLD, None, first_interface=Interface.BED, position=awake)
        else:
            self.burst(at, Interface.WORLD, None, position=awake)
        return at + 0.04

    def after(self, left, sky, steps=(0.5, 1.0, 1.5)):
        for step in steps[:-1]:
            self.burst(left + step, Interface.WORLD, None, position=AWAKE)
        return self.burst(left + steps[-1], Interface.WORLD, sky, position=AWAKE)

    def test_real_sleep_timeline_is_a_wake_anchored_at_leaving_the_bed(self):
        """Retour en vue de jeu au bord du lit après un séjour plausible : réveil inféré, ancré à la sortie du lit, ciel
        non lu (vue horizontale, F3 en haut). Un ciel de jour lu ensuite le confirme, sans changer l'ancrage."""
        left = self.real_sleep()
        for at, ticks in ((left + 0.5, 10), (left + 1.0, 20)):  # fondu puis aube : ciel encore indécidable
            phase, tick = self.burst(at, Interface.WORLD, None, position=AWAKE)
            self.assertEqual((phase.value, tick.value), ("jour", ticks))
            self.assertIn("inféré", phase.evidence)
            self.assertLessEqual(phase.confidence, 0.5)
        phase, tick = self.burst(left + 1.5, Interface.WORLD, "jour", position=AWAKE)
        self.assertEqual((phase.value, tick.value), ("jour", 30))  # ancré à la sortie du lit
        self.assertEqual((phase.source, tick.source), (Source.DERIVED, Source.DERIVED))
        self.assertNotIn("inféré", phase.evidence)
        phase, tick = self.burst(left + 2.0, Interface.WORLD, None, position=AWAKE)  # confirmé : plus d'inférence
        self.assertEqual((phase.value, tick.value), (None, 40))

    def test_a_bed_screen_with_f3_masked_by_the_chat_is_still_a_followed_sleep(self):
        for hidden in ({"dimension": None}, {}):  # dimension masquée avec la position, ou lue seule
            with self.subTest(hidden=hidden):
                self.setUp()
                left = self.real_sleep(masked=hidden)
                self.assertEqual(self.after(left, "jour")[1].value, 30)

    def test_a_masked_bed_never_weakens_the_refusals(self):
        for name, kwargs in (("séjour trop long", {"bed_seconds": 25.0}), ("sortie trop courte", {"bed_seconds": 2.0}),
                             ("autre dimension", {"masked": {"dimension": "minecraft:the_nether"}}),
                             ("entrée de jour", {"entry_sky": "jour", "masked": {}})):
            with self.subTest(name):
                self.setUp()
                kwargs.setdefault("masked", {})
                left = self.real_sleep(**kwargs)
                self.assertIsNone(self.after(left, "jour")[1].value)
        # sans vue de jeu lue avant le lit (aucune position d'entrée) : pas de coucher suivi
        self.setUp()
        self.burst(100, Interface.WORLD, "nuit", position=None)
        for step in range(1, 12):
            self.burst(100 + step / 2, Interface.BED, position=None, dimension=None)
        self.assertIsNone(self.after(106.0, "jour")[1].value)
        # position illisible à la sortie : la rafale est refusée, rien n'est ancré
        self.setUp()
        left = self.real_sleep(masked={})
        self.burst(left + 0.5, Interface.WORLD, None, position=None)
        self.assertIsNone(self.burst(left + 1.0, Interface.WORLD, "jour", position=AWAKE)[1].value)

    def test_wake_without_a_mixed_burst_or_from_dusk_sky_is_also_verified(self):
        for kwargs in ({"leave_mixed": False}, {"entry_sky": None}):
            with self.subTest(**kwargs):
                self.setUp()
                left = self.real_sleep(**kwargs)
                self.assertEqual(self.after(left, "jour")[1].value, 30)

    def test_entry_in_daylight_leaving_early_or_staying_in_the_dark_never_anchor(self):
        for name, kwargs, sky_after in (("entrée de jour", {"entry_sky": "jour"}, "jour"),
                                        ("sortie trop courte", {"bed_seconds": 2.0}, "jour"),
                                        ("nuit après la sortie", {}, "nuit")):
            with self.subTest(name):
                self.setUp()
                left = self.real_sleep(**kwargs)
                self.assertIsNone(self.after(left, sky_after)[1].value)
                self.assertIsNone(self.burst(left + 2.0, Interface.WORLD, "jour", position=AWAKE)[1].value)

    def test_an_inferred_wake_is_contradicted_by_a_night_sky(self):
        """Quitter le lit sans dormir (la nuit dure) : un ciel de nuit lu ensuite abandonne le réveil inféré."""
        left = self.real_sleep()
        self.assertEqual(self.burst(left + 0.5, Interface.WORLD, None, position=AWAKE)[0].value, "jour")
        phase, tick = self.burst(left + 1.0, Interface.WORLD, "nuit", position=AWAKE)
        self.assertEqual((phase.value, tick.value), (None, None))
        self.assertIsNone(self.burst(left + 1.5, Interface.WORLD, None, position=AWAKE)[1].value)

    def test_a_night_sky_at_the_first_world_frame_never_infers_a_wake(self):
        left = self.real_sleep()
        self.assertIsNone(self.burst(left + 0.5, Interface.WORLD, "nuit", position=AWAKE)[1].value)
        self.assertIsNone(self.burst(left + 1.0, Interface.WORLD, None, position=AWAKE)[1].value)

    def test_an_inferred_wake_needs_a_readable_position_near_the_bed(self):
        left = self.real_sleep(leave_mixed=False, masked={}, awake=None)  # position illisible à la sortie
        self.assertIsNone(self.burst(left + 0.5, Interface.WORLD, None, position=None)[1].value)

    def test_a_frame_taken_by_the_engine_between_the_world_burst_and_the_bed_does_not_lose_the_sleep(self):
        """Essai en jeu : la garde du clic prend une trame entre la dernière rafale de jeu et la première du lit
        (numéros 2 d'écart, 0,3 s) ; le coucher doit rester suivi. Au-delà de la borne de temps, il est perdu."""
        for skip, gap, kept in ((1, 0.3, True), (3, 0.9, True), (1, 1.4, False)):
            with self.subTest(skip=skip, gap=gap):
                self.setUp()
                self.burst(100, Interface.WORLD, "nuit")
                self.seq += skip
                at = 100.04 + gap
                for step in range(0, 12):
                    self.burst(at + step / 2, Interface.BED)
                left = at + 6.0
                self.burst(left, Interface.WORLD, None, position=AWAKE)
                phase, tick = self.burst(left + 0.5, Interface.WORLD, None, position=AWAKE)
                self.assertEqual(tick.value is not None, kept)

    def test_other_mixed_bursts_still_reset_the_sleep_candidate(self):
        for first, last in ((Interface.WORLD, Interface.CHEST), (Interface.PAUSE, Interface.BED),
                            (Interface.BED, Interface.CHEST), (Interface.BED, Interface.PAUSE)):
            with self.subTest(first=first, last=last):
                self.setUp()
                left = self.real_sleep(leave_mixed=False)
                self.burst(left + 0.5, last, "jour", first_interface=first, position=AWAKE)
                self.assertIsNone(self.burst(left + 1.0, Interface.WORLD, "jour", position=AWAKE)[1].value)

    def test_leaving_far_from_the_bed_or_losing_continuity_in_the_fade_abandons_the_wake(self):
        for options in ({"position": (110.0, 65.0, 102.5)}, {"valid": False}, {"dimension": None}):
            with self.subTest(options=options):
                self.setUp()
                far = options.get("position", AWAKE)
                left = self.real_sleep(leave_mixed=False, awake=far)  # sortie loin du lit : rien d'ancré
                self.burst(left + 0.5, Interface.WORLD, None, **{"position": AWAKE, **options})
                self.assertIsNone(self.burst(left + 1.0, Interface.WORLD, "jour", position=AWAKE)[1].value)

    def test_strict_visual_sky(self):
        for sky in ("jour", "nuit", None):
            with self.subTest(sky=sky):
                self.assertEqual(visual_phase(self.sample(1, Interface.WORLD, sky)), sky)
        self.assertIsNone(visual_phase(self.sample(1, Interface.PAUSE, "jour")))
        self.assertIsNone(visual_phase(self.sample(1, Interface.WORLD, "nuit", dimension="minecraft:the_nether")))
        solid = fx.Canvas(320, 240, (110, 150, 225)).freeze()
        sample = self.sample(1, Interface.WORLD, "jour")
        blank = replace(sample, capture=replace(sample.capture, frame=solid))
        self.assertIsNone(visual_phase(blank))

    def test_visual_day_or_star_field_alone_is_never_an_engine_phase(self):
        for sky in ("jour", "nuit"):
            phase, tick = self.burst(100, Interface.WORLD, sky)
            self.assertIn(f"indice visuel {sky}", phase.evidence)
            self.assertEqual((phase.value, tick.value), (None, None))

    def test_continuous_wake_anchors_tick_zero_then_confidence_decays(self):
        _, wake_tick = self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "jour")
        self.assertEqual((phase.value, tick.value), ("jour", 10))
        self.assertLess(tick.confidence, wake_tick.confidence)
        phase, tick = self.burst(107.0, Interface.CHEST)
        self.assertIsNone(phase.value)
        self.assertEqual(tick.value, 20)
        phase, tick = self.burst(107.5, Interface.CHEST, "jour")
        self.assertEqual((phase.value, tick.value), ("jour", 30))

    def test_early_exit_wrong_bed_and_waking_in_darkness_cannot_anchor(self):
        self.burst(100, Interface.WORLD, "nuit")
        self.burst(100.5, Interface.BED)
        self.assertIsNone(self.burst(101, Interface.WORLD, "jour")[1].value)
        for sky, position in (("nuit", NEAR_BED), ("jour", (110.0, 65.0, 102.5))):
            with self.subTest(sky=sky, position=position):
                self.sleep_sequence()
                self.assertIsNone(self.burst(106, Interface.WORLD, sky, position=position)[1].value)

    def test_bed_menu_needs_the_preceding_night_view_with_an_identified_bed(self):
        self.burst(100, Interface.WORLD, "nuit", bed=None)
        for offset in range(1, 12):
            self.burst(100 + offset / 2, Interface.BED)
        self.assertIsNone(self.burst(106, Interface.WORLD, "jour")[1].value)

    def test_focus_pause_sequence_gap_and_context_loss_invalidate_clock(self):
        breaks = (
            (107.5, Interface.WORLD, {}),
            (106.5, Interface.PAUSE, {}),
            (106.5, Interface.WORLD, {"valid": False}),
            (106.5, Interface.WORLD, {"win": fx.window(320, 240, foreground=False)}),
            (106.5, Interface.WORLD, {"win": fx.window(320, 240, origin=(300, 200))}),
            (106.5, Interface.WORLD, {"dimension": None}),
            (106.5, Interface.WORLD, {"context": ("new-session", "profil", OVERWORLD)}),
        )
        for at, interface, options in breaks:
            with self.subTest(at=at, interface=interface, options=options):
                self.wake()
                self.assertEqual(tuple(field.value for field in self.burst(at, interface, "jour", **options)),
                                 (None, None))
                self.assertIsNone(self.burst(at + 0.5, Interface.WORLD, "jour")[1].value)
        self.wake()
        self.seq += 1
        self.assertIsNone(self.burst(106.5, Interface.WORLD, "jour")[1].value)

    def test_repeated_frozen_frames_never_keep_advancing_the_phase(self):
        self.wake()
        self.burst(106.5, Interface.WORLD, "jour", marker=8)
        self.burst(107, Interface.WORLD, "jour", marker=8)
        phase, tick = self.burst(107.6, Interface.WORLD, "jour", marker=8)
        self.assertEqual((phase.value, tick.value), (None, None))
        self.assertIn("identiques", phase.evidence)

    def test_disagreeing_visual_sources_clear_the_counter(self):
        self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "nuit")
        self.assertEqual((phase.quality, tick.quality), (Quality.INCONSISTENT, Quality.INCONSISTENT))
        self.assertIsNone(self.burst(107, Interface.WORLD, "jour")[1].value)

    def test_masked_pixels_and_discordant_burst_cannot_confirm_phase(self):
        self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "jour", first_sky="nuit")
        self.assertIsNone(phase.value)
        self.assertTrue(tick.ok)
        phase, tick = self.burst(107, Interface.WORLD)
        self.assertIsNone(phase.value)
        self.assertTrue(tick.ok)

    def test_night_requires_visual_agreement_and_a_tick_outside_transition_margins(self):
        for day_tick, sky, expected in ((12542, "nuit", None), (13500, "nuit", "nuit"), (22500, "nuit", None),
                                        (13500, None, None), (13500, "jour", None), (24000, "jour", None)):
            with self.subTest(day_tick=day_tick, sky=sky):
                self.wake()
                self.memory = replace(self.memory, wake_at=106.54 - day_tick / 20)
                self.assertEqual(self.burst(106.5, Interface.WORLD, sky)[0].value, expected)
        self.assertEqual(phase_for_tick(0), "jour")
        self.assertIsNone(phase_for_tick(12000))
        self.assertIsNone(phase_for_tick(12542))
        self.assertEqual(phase_for_tick(13500), "nuit")
        self.assertIsNone(phase_for_tick(22500))

    def test_clock_reaches_validated_night_through_a_continuous_simulated_day(self):
        self.wake()
        for half_second in range(1, 1351):
            elapsed = half_second / 2
            sky = "jour" if elapsed < 580 else None
            if elapsed >= 650:
                sky = "nuit"
            phase, tick = self.burst(106 + elapsed, Interface.WORLD, sky)
        self.assertEqual((phase.value, tick.value), ("nuit", 13500))


if __name__ == "__main__":
    unittest.main()


REPLAY = ROOT / "captures" / "qualification-e6" / "sommeil"
REPLAY2 = ROOT / "captures" / "qualification-e6" / "sommeil-2"


@dataclass(frozen=True)
class _Frame:
    width: int
    height: int
    rgb: bytes


@unittest.skipUnless(REPLAY.is_dir() and len([p for p in REPLAY.glob("*.png") if p.stem[0].isdigit()]) >= 30,
                     "trames réelles locales de sommeil absentes (ignorées par Git)")
class SleepReplayTests(unittest.TestCase):
    """Rejeu passif des 30 trames réelles d'un sommeil (1.20.6 vanilla, 2752x1104, échelle 4, F3, nuit) : jamais
    d'entrée, jamais de Minecraft. Position et lit sont ceux de F3 relevés sur les captures."""

    BED = (-6, -60, 11)

    @classmethod
    def setUpClass(cls):
        def ok(value):
            return Field.valid(value, Source.CONFIG, 0.9, None, "test")
        profile = ClientProfile(resolution=(2752, 1104), version=ok("1.20.6"),
                                gui_scale=Field.valid(4, Source.DERIVED, 1.0, None, "test"),
                                key_codes=ok((("key.forward", 0x11),)), reduced_debug_info=ok(False))
        cls.profile = profile
        window = WindowIdentity(1, 1, "Minecraft", (0, 0, 2752, 1104), 96, True, False)
        hidden, shown = CursorState(False, None), CursorState(True, (1376, 552))
        cls.names = sorted(path.stem for path in REPLAY.glob("*.png") if path.stem[0].isdigit())
        cls.frames, cls.interfaces, cls.captures = {}, {}, {}
        for seq, name in enumerate(cls.names):
            sheet = read_png(str(REPLAY / f"{name}.png"))
            pixels = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[..., :3]
            frame = _Frame(sheet.width, sheet.height, pixels.tobytes())
            at = -0.5 if name.startswith("00.0") else float(name[:4])
            # curseur système visible à l'écran du lit, masqué en vue de jeu (la trame ne le montre pas)
            cursor = shown if cls._in_bed_period(name) else hidden
            reading = read_interface(frame, profile, captured_at=at, cursor=cursor, contents=False)
            cls.interfaces[name] = reading.interface.value
            cls.captures[name] = CapturedFrame(seq, frame, window, cursor, at, 1e9 + at)

    @staticmethod
    def _in_bed_period(name):
        return not name.startswith("00.0") and float(name[:4]) <= 4.7

    def sample(self, name, seq=None):
        capture = self.captures[name]
        if seq is not None:
            capture = replace(capture, seq=seq)
        awake = name.startswith("00.0") or float(name[:4]) >= 5.2
        position = (-4.5, -60.0, 9.5) if name.startswith("00.0") else (
            (-5.5, -60.0, 10.5) if awake else (-5.5, -59.4375, 11.5))
        return PhaseSample(capture, self.interfaces[name], OVERWORLD, position,
                           self.BED if name.startswith("00.0") else None)

    def test_each_frame_reads_as_the_expected_interface(self):
        for name in self.names:
            expected = Interface.BED if name != "00.0-avant" and float(name[:4]) <= 4.7 else Interface.WORLD
            with self.subTest(frame=name):
                self.assertEqual(self.interfaces[name], expected)

    def test_the_bed_screen_stays_recognised_when_the_fade_is_darker_than_captured(self):
        """Le fondu peut être plus sombre que les captures : le monde est assombri (le bouton ne l'est pas)."""
        for name in ("00.5", "02.4", "04.7"):
            for factor in (0.7, 0.5, 0.3):
                with self.subTest(frame=name, factor=factor):
                    frame = self.captures[name].frame
                    pixels = np.frombuffer(frame.rgb, np.uint8).reshape(frame.height, frame.width, 3).copy()
                    button = pixels[940:1020, 900:1850].copy()
                    pixels = (pixels * factor).astype(np.uint8)
                    pixels[940:1020, 900:1850] = button
                    dark = _Frame(frame.width, frame.height, pixels.tobytes())
                    reading = read_interface(dark, self.profile, captured_at=1.0, cursor=CursorState(True, (5, 5)),
                                             contents=False)
                    self.assertEqual(reading.interface.value, Interface.BED)

    @unittest.skipUnless((REPLAY / "chat-plein.png").is_file(), "capture du chat plein absente (ignorée par Git)")
    def test_full_chat_history_over_f3_is_a_bed_screen_with_an_unreadable_position(self):
        sheet = read_png(str(REPLAY / "chat-plein.png"))
        pixels = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[..., :3]
        frame = _Frame(sheet.width, sheet.height, pixels.tobytes())
        reading = read_interface(frame, self.profile, captured_at=1.0, cursor=CursorState(True, (5, 5)),
                                 contents=False)
        self.assertEqual(reading.interface.value, Interface.BED)

    def wake_ticks(self, bursts):
        memory, results = PhaseMemory(), []
        for first, last in bursts:
            _, tick, memory = read_phase(memory, first, last, context=CONTEXT)
            results.append((first.capture.captured_at, tick.value))
        return results

    def test_consecutive_bursts_recognise_the_wake_whatever_the_alignment(self):
        names = self.names
        samples = [self.sample(name, seq + 1) for seq, name in enumerate(names)]
        pairs = list(zip(samples, samples[1:], strict=False))
        avant = self.sample("00.0-avant", 0)
        twin = replace(avant, capture=replace(avant.capture, seq=1, captured_at=-0.45))
        cases = {
            "paires disjointes, premiere rafale mixte": pairs[0::2],
            "paires disjointes decalees, vue de jeu avant": [(avant, twin)] + [(a, b) for a, b in pairs[1::2]],
        }
        for label, bursts in cases.items():
            with self.subTest(label):
                ticks = [tick for _, tick in self.wake_ticks(bursts) if tick is not None]
                self.assertTrue(ticks, "aucun réveil reconnu")
                self.assertTrue(0 <= ticks[0] <= 20 * WAKE_CONFIRM, ticks)  # ancré à la sortie du lit (≈ 5,2 s)
                self.assertEqual(ticks, sorted(ticks))


@unittest.skipUnless(REPLAY2.is_dir() and (REPLAY2 / "02.4.png").is_file(),
                     "trames réelles locales du second sommeil absentes (ignorées par Git)")
class SecondSleepReplayTests(unittest.TestCase):
    """Rejeu passif du second sommeil réel (1.20.6 vanilla, 2752x1104, échelle 4) : l'écran du lit reste reconnu avec
    le curseur système sur le bouton et avec une notification grise en haut à droite (fond d'un bouton)."""

    def read(self, name, *, toast=False, cursor):
        sheet = read_png(str(REPLAY2 / f"{name}.png"))
        pixels = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[..., :3].copy()
        if toast:
            pixels[20:100, 2000:2700] = (111, 111, 111)
        profile = ClientProfile(resolution=(2752, 1104), version=Field.valid("1.20.6", Source.CONFIG, 0.9, None, "t"),
                                gui_scale=Field.valid(4, Source.DERIVED, 1.0, None, "test"),
                                key_codes=Field.valid((("key.forward", 0x11),), Source.CONFIG, 0.9, None, "t"),
                                reduced_debug_info=Field.valid(False, Source.CONFIG, 0.9, None, "t"))
        frame = _Frame(sheet.width, sheet.height, pixels.tobytes())
        return read_interface(frame, profile, captured_at=1.0, cursor=cursor, contents=False)

    def test_bed_screen_with_the_cursor_over_the_button_or_a_grey_toast(self):
        for name in ("00.5", "02.4", "04.7"):
            for toast in (False, True):
                for cursor in (CursorState(True, (1376, 552)), CursorState(True, (1376, 950)), CursorState(True, None)):
                    with self.subTest(frame=name, toast=toast, cursor=cursor.client_xy):
                        self.assertEqual(self.read(name, toast=toast, cursor=cursor).interface.value, Interface.BED)
