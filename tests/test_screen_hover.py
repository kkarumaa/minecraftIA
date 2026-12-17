"""Lot ID4 : câblage du survol (S3 -> S4) dans le backend écran, **en simulation** (docs/identification-objets.md).

Trames fictives avec une vraie infobulle (liseré, glyphes), bureau simulé : aucune fenêtre Minecraft, aucune entrée
envoyée au système, aucun poids de modèle. Les horloges sont réelles (``Engine.observe`` compare à
``time.monotonic``). Ce qu'on prouve ici : confirmation de la pile source avant tout clic (I4), apprentissage borné
et persisté (I5), circuit de validation du survol (curseur vide, arrêt, focus, relâchement)."""

import dataclasses
import functools
import json
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.client_files import read_png
from runtime.icon_store import calibration_path
from runtime.screen_control import ScreenControl, ScreenInputs
from runtime.screen_observer import ScreenObserver, load_icon_reader

import screen_fixtures as fx
from minecraftia.engine import Engine, Stopped
from minecraftia.screen_click import ClickSequencer
from minecraftia.screen_contracts import CapturedFrame, CursorState, Rect, WindowIdentity
from minecraftia.screen_icons import (
    _BLENDED_TOP,
    TOOLTIP_COLORS,
    TOOLTIP_STYLE,
    TOOLTIP_TOP_BORDER,
    ConfirmStatus,
    FingerprintIconReader,
    IconCalibration,
    IconGeometry,
    _rgb_in_any,
    confirm_item_name,
    has_tooltip_frame,
    item_names_from_lang,
    locate_tooltip,
    read_hover_tooltip,
)
from minecraftia.screen_identity import needs_tooltip_confirmation
from minecraftia.screen_input import LEFT_BUTTON, InputRefused
from minecraftia.screen_menus import read_confirmation, read_interface
from minecraftia.screen_observation import Field, Interface, Quality, Source
from minecraftia.screen_policy import ScreenPolicy
from minecraftia.screen_text import TemplateGlyphReader, TextStyle, font_from_glyph_sheet
from minecraftia.state import Config, IdentityConfig, Uncertain

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}
COBBLE, IRON, TORCH = "minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:torch"
LANG = {"item.minecraft.cobblestone": "Cobblestone", "item.minecraft.iron_ingot": "Iron Ingot",
        "item.minecraft.torch": "Torch", "item.minecraft.coal": "Coal", "item.minecraft.charcoal": "Coal"}
NAME_OF = {COBBLE: "Cobblestone", IRON: "Iron Ingot", TORCH: "Torch"}
TAKE = {"direction": "take", "item": COBBLE, "quantity": 64}


def draw_tooltip(canvas, name, x, y, scale, *, full_width=False, ink=(252, 252, 252), shadow=(62, 62, 62)):
    """Infobulle fictive à une ligne, au format mesuré (liserés, fond, encre et ombre) ; ``x, y`` : origine du texte."""
    width, height = (len(name) * fx.ADVANCE + 2) * scale, (fx.GLYPH_H + 1) * scale
    canvas.rect(x - 3 * scale, y - 3 * scale, width + 4 * scale, height + 5 * scale, (27, 12, 27))
    canvas.rect(x, y - 3 * scale, width, scale, (44, 8, 99))
    canvas.rect(x - 3 * scale, y, scale, height, (39, 20, 92))
    canvas.rect(x + width, y, scale, height, (38, 6, 82))
    canvas.rect(x, y + height + scale, width, scale, (29, 6, 62))
    if full_width:
        # Le liseré rejoint les montants. Avec l'ancienne plage, une teinte sombre
        # au milieu et les extrémités plus claires découpaient sa partie visible.
        canvas.rect(x - 3 * scale, y - 3 * scale, width + 4 * scale, scale, (46, 10, 101))
        canvas.rect(x - 2 * scale, y - 3 * scale, width // 2, scale, (44, 8, 99))
        canvas.rect(x + width // 2, y - 3 * scale, width // 2, scale, (40, 4, 95))
        canvas.rect(x - 3 * scale, y + height + scale, width + 4 * scale, scale, (29, 6, 62))
        canvas.rect(x - 3 * scale, y, scale, height, (26, 2, 56))
    for advance, char in enumerate(name):
        canvas.glyph(x + (advance * fx.ADVANCE + 1) * scale, y + scale, char, scale, shadow)
    for advance, char in enumerate(name):
        canvas.glyph(x + advance * fx.ADVANCE * scale, y, char, scale, ink)
    return Rect(x, y, width, height)


def palette(name):
    """Encre et ombre rendues d'une couleur de la palette de formatage (mesurées en 1.20.6)."""
    entry = next(color for color in TOOLTIP_COLORS if color[0] == name)
    return entry[1][1], entry[2][1]


def draw_multiline_tooltip(canvas, lines, x, y, scale, *, colors=None, blended=False, width=None,
                           full_width=False):
    """Infobulle fictive à plusieurs lignes au format vanilla : ``(L + 1)`` lignes GUI par ligne de texte, le titre en
    ajoutant 2 ; zone de texte de ``(L + 1) * n + 1`` lignes (``L`` : glyphe et ombre). ``lines`` : textes ;
    ``colors`` : ``(encre, ombre)`` par ligne (blanc par défaut). ``blended`` : liseré en dégradé mélangé à la trame.
    ``x, y`` : origine du texte de la première ligne ; rend son rectangle (toute la largeur du cadre)."""
    cells = fx.GLYPH_H + 1
    pitch, count = cells + 1, len(lines)
    rows = pitch * count + 1
    width = width or max(len(line) for line in lines) * fx.ADVANCE + 2
    width, height = width * scale, rows * scale
    if blended:
        def mix(px, py, color, alpha):
            at = (py * canvas.width + px) * 3
            canvas.pixels[at:at + 3] = bytes(blend_pixel(canvas.pixels[at:at + 3], color, alpha / 255))

        left, top, right, bottom = x - 3 * scale, y - 3 * scale, x + width + scale, y + height + 3 * scale
        for py in range(top, bottom):
            for px in range(left, right):
                mix(px, py, (16, 0, 16), 0xF0)
        for px in range(left, right):
            for offset in range(scale):
                mix(px, top + offset, (80, 0, 255), 0x50)
                mix(px, y + height + scale + offset, (40, 0, 127), 0x50)
        for row in range(-2, rows + 1):
            # Dégradé vanilla : de deux lignes GUI au-dessus du texte à une ligne sous sa dernière ligne.
            along = (row + 2.5) / (rows + 3)
            color = tuple(a + (b - a) * along for a, b in zip((80, 0, 255), (40, 0, 127), strict=True))
            for py in range(y + row * scale, y + (row + 1) * scale):
                for px in (*range(left, left + scale), *range(x + width, x + width + scale)):
                    mix(px, py, color, 0x50)
    else:
        canvas.rect(x - 3 * scale, y - 3 * scale, width + 4 * scale, height + 5 * scale, (27, 12, 27))
        canvas.rect(x, y - 3 * scale, width, scale, (44, 8, 99))
        canvas.rect(x - 3 * scale, y, scale, height, (39, 20, 92))
        canvas.rect(x + width, y, scale, height, (38, 6, 82))
        canvas.rect(x, y + height + scale, width, scale, (29, 6, 62))
        if full_width:  # les liserés haut et bas rejoignent les montants
            canvas.rect(x - 3 * scale, y - 3 * scale, width + 4 * scale, scale, (46, 10, 101))
            canvas.rect(x - 3 * scale, y + height + scale, width + 4 * scale, scale, (29, 6, 62))
    for number, text in enumerate(lines):
        ink, shadow = (colors or {}).get(number, ((252, 252, 252), (62, 62, 62)))
        top = y if number == 0 else y + (pitch * number + 2) * scale
        for advance, char in enumerate(text):
            canvas.glyph(x + (advance * fx.ADVANCE + 1) * scale, top + scale, char, scale, shadow)
        for advance, char in enumerate(text):
            canvas.glyph(x + advance * fx.ADVANCE * scale, top, char, scale, ink)
    return Rect(x, y, width, (cells) * scale)


NOISE_COLORS = ((0, 0, 0), (255, 255, 255), (255, 200, 0), (200, 50, 20), (40, 40, 40), (139, 139, 139),
                (30, 120, 255), (90, 220, 90))


def blend_pixel(under, color, alpha):
    return tuple(int(round(c * alpha + u * (1 - alpha))) for c, u in zip(color, under, strict=True))


def draw_blended_tooltip(canvas, name, x, y, scale, *, border_top=(80, 0, 255), border_bottom=(40, 0, 127),
                         border_alpha=0x50, background=(16, 0, 16), background_alpha=0xF0, ink=(252, 252, 252)):
    """Infobulle au rendu vanilla : fond ``0xF0100010`` puis liseré en dégradé à l'alpha ``0x50`` mélangés à ce que
    la trame montrait déjà (``canvas`` doit déjà contenir les icônes voisines). ``x, y`` : origine du texte."""
    width, height = (len(name) * fx.ADVANCE + 2) * scale, (fx.GLYPH_H + 1) * scale

    def mix(px, py, color, alpha):
        at = (py * canvas.width + px) * 3
        canvas.pixels[at:at + 3] = bytes(blend_pixel(canvas.pixels[at:at + 3], color, alpha / 255))

    left, top, right, bottom = x - 3 * scale, y - 3 * scale, x + width + scale, y + height + 3 * scale
    for py in range(top, bottom):
        for px in range(left, right):
            mix(px, py, background, background_alpha)
    rows = height // scale

    def edge(px, py, along):
        color = tuple(a + (b - a) * along for a, b in zip(border_top, border_bottom, strict=True))
        mix(px, py, color, border_alpha)

    for px in range(left, right):
        for offset in range(scale):
            edge(px, top + offset, 0)
            edge(px, y + height + scale + offset, 1)
    for row in range(rows + 2):
        for py in range(y + (row - 1) * scale, y + row * scale):
            for px in (*range(left, left + scale), *range(x + width, x + width + scale)):
                edge(px, py, (row + 1) / (rows + 3))
    for advance, char in enumerate(name):
        canvas.glyph(x + (advance * fx.ADVANCE + 1) * scale, y + scale, char, scale, (62, 62, 62))
    for advance, char in enumerate(name):
        canvas.glyph(x + advance * fx.ADVANCE * scale, y, char, scale, ink)
    return Rect(x, y, width, height)


@functools.lru_cache(maxsize=64)
def _noisy_pixels(width, height, scale, seed):
    rng = random.Random(seed)
    canvas = fx.Canvas(width, height)
    for py in range(0, height, scale):
        for px in range(0, width, scale):
            canvas.rect(px, py, scale, scale, rng.choice(NOISE_COLORS))
    return bytes(canvas.pixels)


def noisy_canvas(width, height, scale, seed):
    """Fond fictif d'icônes voisines : un pixel GUI sur deux change de teinte, extrêmes compris. Le fond d'une graine
    est tiré une seule fois ; chaque appel rend une toile neuve que le test peut modifier."""
    canvas = fx.Canvas(width, height)
    canvas.pixels = bytearray(_noisy_pixels(width, height, scale, seed))
    return canvas


REPLAY = ROOT / "captures" / "qualification-e6" / "id4-survol"
REPLAY_CONFIG = REPLAY.parent / "config-identification.json"
REPLAY_FRAMES = {"7ed0795f-1": "Coal", "7ed0795f-2": "Coal", "7ed0795f-3": "Coal", "bf7ae38a-1": "Coal",
                 "bf7ae38a-2": "Coal", "bf7ae38a-3": "Coal", "d7b2e684-1": "Iron Ingot", "d7b2e684-2": "Bucket"}


@unittest.skipUnless(REPLAY_CONFIG.is_file() and all((REPLAY / f"{name}-hover_frame.png").is_file()
                                                     for name in REPLAY_FRAMES),
                     "trames réelles locales de qualification absentes (ignorées par Git)")
class RealFrameReplayTests(unittest.TestCase):
    """Rejeu passif des trames réelles locales : jamais d'entrée, jamais de Minecraft."""

    @classmethod
    def setUpClass(cls):
        config = json.loads(REPLAY_CONFIG.read_text(encoding="utf-8-sig"))["screen"]
        cls.font = font_from_glyph_sheet(read_png(config["font_path"], config.get("font_member")))

    @staticmethod
    def load(name):
        sheet = read_png(REPLAY / name)
        pixels = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[:, :, :3]
        return fx.FakeFrame(sheet.width, sheet.height, pixels.tobytes()), pixels

    @staticmethod
    def candidate_cursors(pixels, scale):
        """Curseurs compatibles avec chaque segment de liseré haut, sans coordonnée enregistrée."""
        mask = _rgb_in_any(pixels.astype(int), TOOLTIP_TOP_BORDER, _BLENDED_TOP)
        found = set()
        for row in np.flatnonzero(mask.sum(axis=1) >= 12 * scale):
            edges = np.flatnonzero(np.diff(np.r_[False, mask[row], False]))
            for start in edges[::2]:
                for text_x in (int(start), int(start) + 3 * scale):
                    found.add((text_x - 12 * scale, int(row) + 3 * scale + 12 * scale))
        return found

    def test_every_real_hover_frame_reads_its_item_and_no_other_name(self):
        for name, expected in REPLAY_FRAMES.items():
            with self.subTest(frame=name):
                scale = json.loads((REPLAY / f"{name}.json").read_text(encoding="utf-8-sig"))["scale"]
                reader = TemplateGlyphReader(self.font, scale, style=TOOLTIP_STYLE)
                frame, pixels = self.load(f"{name}-hover_frame.png")
                names = set()
                for cursor in self.candidate_cursors(pixels, scale):
                    result = read_hover_tooltip(frame, cursor, [reader], captured_at=1.0)
                    if result.ok:
                        names.add(result.value)
                self.assertEqual(names, {expected})

    def test_real_parked_frames_give_no_name_near_the_hover_cursor(self):
        for name in REPLAY_FRAMES:
            with self.subTest(frame=name):
                scale = json.loads((REPLAY / f"{name}.json").read_text(encoding="utf-8-sig"))["scale"]
                reader = TemplateGlyphReader(self.font, scale, style=TOOLTIP_STYLE)
                _, hover_pixels = self.load(f"{name}-hover_frame.png")
                frame, _ = self.load(f"{name}-return_frame.png")
                for cursor in self.candidate_cursors(hover_pixels, scale):
                    self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)


COLOURED_FRAMES = {"4ac0da6b-1": "Golden Apple", "4ac0da6b-2": "Arrow of Swiftness"}


@unittest.skipUnless(REPLAY_CONFIG.is_file() and all((REPLAY / f"{name}-hover_frame.png").is_file()
                                                     for name in COLOURED_FRAMES),
                     "trames réelles locales de qualification absentes (ignorées par Git)")
class RealColouredFrameReplayTests(unittest.TestCase):
    """Rejeu passif des trames locales d'infobulles colorée (pomme dorée, aqua) et à quatre lignes (flèche de
    rapidité, qui recouvre une grande partie du menu). Les trames de 10.26 et 10.37 sont rejouées par la classe
    mère, inchangées."""

    load = staticmethod(RealFrameReplayTests.load)
    candidate_cursors = staticmethod(RealFrameReplayTests.candidate_cursors)

    @classmethod
    def setUpClass(cls):
        RealFrameReplayTests.setUpClass.__func__(cls)

    def test_the_aqua_name_and_the_four_line_tooltip_are_read(self):
        for name, expected in COLOURED_FRAMES.items():
            with self.subTest(frame=name):
                scale = json.loads((REPLAY / f"{name}.json").read_text(encoding="utf-8-sig"))["scale"]
                reader = TemplateGlyphReader(self.font, scale, style=TOOLTIP_STYLE)
                frame, pixels = self.load(f"{name}-hover_frame.png")
                names, framed = set(), False
                for cursor in self.candidate_cursors(pixels, scale):
                    result = read_hover_tooltip(frame, cursor, [reader], captured_at=1.0)
                    framed |= has_tooltip_frame(frame, cursor, scale)
                    if result.ok:
                        names.add(result.value)
                self.assertEqual(names, {expected})
                self.assertTrue(framed)

    def test_the_hover_guard_reads_the_arrow_name_when_the_tooltip_hides_the_menu(self):
        """Trame survolée réelle de la flèche (échelle 4, l'infobulle recouvre le menu) : le menu n'y est pas établi
        (interface inconnue), mais le nom se lit sous la garde encadrée du survol ; sans lecteur, elle refuse."""
        scale, name = 4, "4ac0da6b-2"
        frame, pixels = self.load(f"{name}-hover_frame.png")
        reader = TemplateGlyphReader(self.font, scale, style=TOOLTIP_STYLE)
        profile = fx.fictive_profile(scale=scale, size=(frame.width, frame.height))
        window = WindowIdentity(1, 1, "Minecraft", (0, 0, frame.width, frame.height), 96, True, False)
        sequencer = ClickSequencer(profile, ScreenPolicy.strict(), grab=lambda **_: None, move=lambda *_: None,
                                   press=lambda *_, **__: None)
        names = set()
        for cursor in self.candidate_cursors(pixels, scale):
            if not read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok:
                continue
            cell = Rect(cursor[0] - 8 * scale, cursor[1] - 8 * scale, 16 * scale, 16 * scale)
            read = SimpleNamespace(
                observation=SimpleNamespace(window=window, menu=SimpleNamespace(
                    fingerprint="coffre", slots=[SimpleNamespace(center=(0, 0))])),
                interface=SimpleNamespace(layout=SimpleNamespace(slots=[cell], scale=scale)))
            captured = CapturedFrame(1, frame, window, CursorState(True, cursor), 1.0, 1.0)

            def read_name(item):
                return read_hover_tooltip(item.frame, item.cursor.client_xy, [reader], captured_at=1.0)

            with self.assertRaises(InputRefused) as refused:
                sequencer._confirm_hover_menu(captured, read, 0)
            self.assertEqual(refused.exception.code, "hover_menu_changed")
            tooltip = sequencer._confirm_hover_menu(captured, read, 0, covered_name=read_name)
            names.add(tooltip.value)
        self.assertEqual(names, {"Arrow of Swiftness"})

    def test_the_return_frame_of_a_coloured_tooltip_gives_no_name(self):
        scale = 4
        reader = TemplateGlyphReader(self.font, scale, style=TOOLTIP_STYLE)
        _, hover_pixels = self.load("4ac0da6b-1-hover_frame.png")
        frame, _ = self.load("4ac0da6b-1-return_frame.png")
        for cursor in self.candidate_cursors(hover_pixels, scale):
            self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)
            self.assertFalse(has_tooltip_frame(frame, cursor, scale))


class TooltipSource(fx.LiveHoverSource):
    """``LiveHoverSource`` dont la case survolée affiche une vraie infobulle à 12 px GUI à droite du curseur.
    ``names`` : nom affiché par indice de case (sinon celui de l'objet) ; ``tooltips`` : faux = infobulle masquée."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.names, self.tooltips, self._tips = {}, True, {}
        self.lines = None  # infobulle à plusieurs lignes (textes), au lieu du nom de l'objet
        self.second = None  # décalage vertical (px GUI) d'un second cadre d'une ligne, avec ``lines``

    def fixture(self):
        base = super().fixture()
        index, xy = self.hovered(), self.cursor.client_xy
        if self.world or index is None or not self.tooltips or self.slots[index] is None or self.carried is not None:
            return base
        name = self.names.get(index, NAME_OF.get(self.slots[index][0], "Unknown"))
        key = (id(base), name, xy, self.lines, self.second)
        if key not in self._tips:
            canvas = fx.Canvas(base.frame.width, base.frame.height)
            canvas.pixels = bytearray(base.frame.rgb)
            if self.lines is not None:
                draw_multiline_tooltip(canvas, self.lines, xy[0] + 12 * self.scale, xy[1] - 12 * self.scale,
                                       self.scale)
                if self.second is not None:
                    draw_tooltip(canvas, "Torch", xy[0] + 12 * self.scale, xy[1] - (12 + self.second) * self.scale,
                                 self.scale)
            else:
                draw_tooltip(canvas, name, xy[0] + 12 * self.scale, xy[1] - 12 * self.scale, self.scale)
            self._tips[key] = dataclasses.replace(base, frame=canvas.freeze())
        return self._tips[key]


class TemplateLike:
    """Lecteur d'icônes de test : le lecteur d'empreintes fictif, mais ses identités se donnent pour des gabarits seuls
    (confiance 0,9, ``Field.candidates``), donc à confirmer par l'infobulle. ``extra`` : candidats supplémentaires."""

    def __init__(self, profile, *, confidence=0.9, extra=()):
        self.base = fx.fictive_icon_reader(profile)
        self.geometry, self.confidence, self.extra = self.base.geometry, confidence, tuple(extra)
        self.calibration = self.base.calibration

    def fingerprint(self, frame, rect):
        return self.base.fingerprint(frame, rect)

    def with_calibration(self, calibration):
        return self

    def identify(self, frame, rect, *, captured_at):
        field = self.base.identify(frame, rect, captured_at=captured_at)
        if field.ok and field.value is not None:
            return Field.valid(field.value, field.source, self.confidence, field.captured_at, "gabarit unique (case)",
                               (field.value, *self.extra))
        return field


class HoverCase(unittest.TestCase):
    """Un coffre simulé (``ChestGame``) derrière un ``ScreenObserver`` réel, un ``ScreenControl`` et un ``Engine``."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Config.load(ROOT / "config.example.json")
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.log, self.tripped = [], []
        self.source = TooltipSource(fx.RealClock(), SPEC, log=self.log)
        self.game = fx.ChestGame(self.source, world=True)
        self.desktop = fx.FakeDesktop(time.monotonic, log=self.log)
        self.desktop.on_input = self.game
        self.build(TemplateLike(self.profile))

    def build(self, icons, *, identity=None, lang=LANG, calibration_dir=True, **options):
        self.observer = ScreenObserver(
            self.source, self.profile, fx.reader_config(self.profile, icons=icons), burst_gap=0.002,
            session_prefix="scr-id4", calibration_dir=self.temp.name if calibration_dir else None,
            identity_config=identity or IdentityConfig(),
            names_loader=None if lang is None else (lambda _language: lang))
        inputs = ScreenInputs(self.desktop, TARGET, self.source, trip_stop=lambda: self.tripped.append(True))
        self.control = ScreenControl(self.observer, inputs, qualified={"open", "close", "transfer_exact"},
                                     reread_delay=0.01, **options)
        self.engine = Engine(self.config, self.control)

    def open_parked(self):
        self.engine.observe()
        self.assertEqual(self.engine.propose("open", {}, self.engine.observe())["status"], "confirmed")
        self.control.maintain_once(only="park")
        return self.engine.observe()

    def clicks(self):
        return [event for event in self.log if event[0] == "button" and event[1:] == (LEFT_BUTTON, True)]

    def points(self):
        return [event for event in self.log if event[0] == "point"]

    def hover_entries(self):
        return [entry for entry in self.control.journal if entry.action == "hover"]

    def center(self, index):
        return self.source.centers[index]

    def assertNoInput(self, since):
        """Ni bouton, ni touche, ni déplacement après la position ``since`` du journal d'événements."""
        self.assertEqual([e for e in self.log[since:] if e[0] in ("button", "key", "point", "move")], [])


# ---------------------------------------------------------------------------------------------------
# Fonctions pures : repérage et lecture de l'infobulle, confirmation par le nom, besoin de confirmer
class TooltipColourAndLineTests(unittest.TestCase):
    """Nom coloré (palette de formatage vanilla) et infobulle à plusieurs lignes : seule la première ligne se lit,
    entièrement, dans une seule couleur de la palette avec son ombre exacte ; dans le doute, illisible."""

    CURSOR = (300, 200)
    LINES = ("Arrow of Swiftness", "Speed (00:22)", "", "When Applied:", "+20 Speed")

    def reader(self, scale):
        return TemplateGlyphReader(fx.fictive_font(), scale, style=TOOLTIP_STYLE)

    def origin(self, scale):
        return self.CURSOR[0] + 12 * scale, self.CURSOR[1] - 12 * scale

    def read(self, canvas, scale):
        return read_hover_tooltip(canvas.freeze(), self.CURSOR, [self.reader(scale)], captured_at=1.0)

    def single(self, scale, name="Iron Ingot", **options):
        canvas = fx.Canvas(1280, 720)
        draw_tooltip(canvas, name, *self.origin(scale), scale, **options)
        return canvas

    def multi(self, scale, lines=None, canvas=None, **options):
        canvas = fx.Canvas(1280, 720) if canvas is None else canvas
        rect = draw_multiline_tooltip(canvas, lines or self.LINES, *self.origin(scale), scale, **options)
        return canvas, rect

    def test_every_vanilla_formatting_colour_name_is_read_with_its_exact_shadow(self):
        names = [name for name, _, _ in TOOLTIP_COLORS]
        self.assertEqual(len(names), 15)  # 16 couleurs de formatage, noir exclu (encre et ombre confondues)
        for scale in (2, 3, 4):
            for name in names:
                ink, shadow = palette(name)
                for full_width in (False, True):
                    with self.subTest(colour=name, scale=scale, full_width=full_width):
                        result = self.read(self.single(scale, ink=ink, shadow=shadow, full_width=full_width), scale)
                        self.assertEqual((result.ok, result.value), (True, "Iron Ingot"), result)

    def test_the_measured_aqua_yellow_and_light_purple_renderings_are_read(self):
        for ink, shadow in (((84, 252, 252), (21, 62, 62)), ((252, 252, 84), (62, 62, 21)),
                            ((252, 84, 252), (62, 21, 62))):
            with self.subTest(ink=ink):
                result = self.read(self.single(4, "Golden Apple", ink=ink, shadow=shadow, full_width=True), 4)
                self.assertEqual((result.ok, result.value), (True, "Golden Apple"), result)

    def test_a_colour_outside_the_palette_or_a_wrong_shadow_is_refused(self):
        aqua_ink, aqua_shadow = palette("aqua")
        cases = {
            "off palette": ((100, 200, 50), (25, 50, 12)),
            "ink one level off": ((84, 252, 251), aqua_shadow),
            "ink of the vanilla value, not rendered": ((85, 255, 255), (21, 63, 63)),
            "shadow one level off": (aqua_ink, (21, 62, 63)),
            "shadow of white": (aqua_ink, (62, 62, 62)),
            "shadow of another colour": (aqua_ink, palette("yellow")[1]),
            "ink without shadow": (aqua_ink, (27, 12, 27)),
            "black": ((0, 0, 0), (0, 0, 0)),
        }
        for label, (ink, shadow) in cases.items():
            with self.subTest(case=label):
                self.assertFalse(self.read(self.single(4, ink=ink, shadow=shadow), 4).ok)

    def test_a_name_in_two_colours_or_with_a_hidden_glyph_is_refused(self):
        scale = 4
        aqua, yellow = palette("aqua"), palette("yellow")
        x, y = self.origin(scale)
        canvas = self.single(scale, ink=aqua[0], shadow=aqua[1])
        canvas.glyph(x + 9 * fx.ADVANCE * scale, y, "t", scale, yellow[0])  # dernière lettre d'une autre couleur
        self.assertFalse(self.read(canvas, scale).ok)
        canvas = self.single(scale, ink=aqua[0], shadow=aqua[1])
        canvas.rect(x + 3 * fx.ADVANCE * scale, y, fx.ADVANCE * scale, 8 * scale, (27, 12, 27))  # glyphe effacé
        self.assertFalse(self.read(canvas, scale).ok)

    def test_a_multi_line_tooltip_gives_its_first_line_inside_one_frame(self):
        for scale in (2, 3, 4):
            for full_width in (False, True):
                with self.subTest(scale=scale, full_width=full_width):
                    colours = {0: palette("white"), 1: palette("blue"), 3: palette("dark_purple"),
                               4: palette("blue")}
                    canvas, rect = self.multi(scale, colors=colours, full_width=full_width)
                    frame = canvas.freeze()
                    located, _ = locate_tooltip(frame, self.CURSOR, scale, self.reader(scale).line_height)
                    self.assertEqual(located, rect)
                    result = read_hover_tooltip(frame, self.CURSOR, [self.reader(scale)], captured_at=1.0)
                    self.assertEqual((result.ok, result.value), (True, "Arrow of Swiftness"), result)

    def test_a_coloured_first_line_is_read_whatever_the_following_lines_are(self):
        aqua = palette("aqua")
        for count in (2, 3, 5, 8):
            for lines in (("Golden Apple", *["Torch"] * (count - 1)), ("Golden Apple", "W" * 30, *[""] * (count - 2))):
                with self.subTest(count=count, wide=len(lines[1]) > 10):
                    canvas, _ = self.multi(4, lines[:count], colors={0: aqua})
                    result = self.read(canvas, 4)
                    self.assertEqual((result.ok, result.value), (True, "Golden Apple"), result)

    def test_a_blended_multi_line_frame_over_neighbouring_icons_is_read(self):
        for scale in (2, 3, 4):
            for seed in range(3):
                with self.subTest(scale=scale, seed=seed):
                    canvas = noisy_canvas(320 * scale, 200 * scale, scale, seed)
                    cursor = (150 * scale, 60 * scale)
                    rect = draw_multiline_tooltip(canvas, self.LINES, cursor[0] + 12 * scale,
                                                  cursor[1] - 12 * scale, scale, blended=True,
                                                  colors={0: palette("aqua")})
                    frame = canvas.freeze()
                    self.assertEqual(locate_tooltip(frame, cursor, scale, self.reader(scale).line_height)[0], rect)
                    result = read_hover_tooltip(frame, cursor, [self.reader(scale)], captured_at=1.0)
                    self.assertEqual((result.ok, result.value), (True, "Arrow of Swiftness"), result)

    def test_a_multi_line_frame_missing_a_side_a_border_or_the_right_height_is_refused(self):
        scale = 4
        reader = self.reader(scale)
        for defect in ("bottom", "bottom_pixel", "left_pixel", "right_pixel", "top_pixel", "one_row_short",
                       "one_row_long", "no_bottom"):
            with self.subTest(defect=defect):
                canvas, rect = self.multi(scale)
                rows = (fx.GLYPH_H + 2) * len(self.LINES) + 1
                bottom = rect.y + rows * scale + scale
                middle = rect.y + rows // 2 * scale
                background = (27, 12, 27)
                if defect == "bottom":
                    canvas.rect(rect.x, bottom, rect.width, scale, (200, 40, 40))
                elif defect == "bottom_pixel":
                    canvas.rect(rect.x + 7 * scale, bottom, 1, 1, background)
                elif defect == "left_pixel":
                    canvas.rect(rect.x - 3 * scale, middle, 1, 1, background)
                elif defect == "right_pixel":
                    canvas.rect(rect.right, middle, 1, 1, background)
                elif defect == "top_pixel":
                    canvas.rect(rect.x + 9, rect.y - 3 * scale, 1, 1, background)
                elif defect == "one_row_short":
                    canvas.rect(rect.x - 3 * scale, bottom, rect.width + 4 * scale, scale, background)
                    canvas.rect(rect.x, bottom - scale, rect.width, scale, (29, 6, 62))
                elif defect == "one_row_long":
                    canvas.rect(rect.x - 3 * scale, bottom, rect.width + 4 * scale, scale, background)
                    canvas.rect(rect.x, bottom + scale, rect.width, scale, (29, 6, 62))
                else:
                    canvas.rect(rect.x - 3 * scale, bottom, rect.width + 4 * scale, scale, background)
                frame = canvas.freeze()
                self.assertIsNone(locate_tooltip(frame, self.CURSOR, scale, reader.line_height)[0])
                self.assertFalse(read_hover_tooltip(frame, self.CURSOR, [reader], captured_at=1.0).ok)

    def test_a_first_line_that_spills_into_the_gap_below_the_title_is_refused(self):
        scale = 4
        canvas, rect = self.multi(scale)
        canvas.rect(rect.x + scale, rect.bottom + scale, scale, scale, (252, 252, 252))
        self.assertFalse(self.read(canvas, scale).ok)

    def test_two_complete_multi_line_frames_are_ambiguous(self):
        scale = 4
        canvas = fx.Canvas(1280, 720)
        for y in (60, 210):
            draw_multiline_tooltip(canvas, self.LINES[:3], self.origin(scale)[0], y, scale)
        frame = canvas.freeze()
        rect, detail = locate_tooltip(frame, self.CURSOR, scale, self.reader(scale).line_height)
        self.assertIsNone(rect)
        self.assertIn("ambigu", detail)
        self.assertFalse(read_hover_tooltip(frame, self.CURSOR, [self.reader(scale)], captured_at=1.0).ok)

    def test_a_tooltip_frame_is_recognised_whatever_its_height_but_only_near_the_cursor(self):
        scale = 4
        for lines in (self.LINES, ("Torch",) * 9):
            canvas, _ = self.multi(scale, lines)
            self.assertTrue(has_tooltip_frame(canvas.freeze(), self.CURSOR, scale))
        canvas = self.single(scale)
        self.assertTrue(has_tooltip_frame(canvas.freeze(), self.CURSOR, scale))
        self.assertFalse(has_tooltip_frame(canvas.freeze(), (self.CURSOR[0] + 300, self.CURSOR[1]), scale))
        self.assertFalse(has_tooltip_frame(fx.Canvas(1280, 720).freeze(), self.CURSOR, scale))
        canvas = self.single(scale)
        canvas.rect(*self.origin(scale), 1, 1, (27, 12, 27))  # un pixel de fond n'enlève pas les montants
        self.assertTrue(has_tooltip_frame(canvas.freeze(), self.CURSOR, scale))
        canvas = self.single(scale)
        x, y = self.origin(scale)
        canvas.rect(x - 3 * scale, y + 2 * scale, scale, 3 * scale, (200, 40, 40))  # montant gauche d'une autre couleur
        self.assertFalse(has_tooltip_frame(canvas.freeze(), self.CURSOR, scale))


# ---------------------------------------------------------------------------------------------------

class TooltipPureTests(unittest.TestCase):
    def reader(self, scale=2):
        return TemplateGlyphReader(fx.fictive_font(), scale, style=TOOLTIP_STYLE)

    def frame(self, name, cursor, scale=2, *, width=1280, height=720, at=None):
        canvas = fx.Canvas(width, height)
        if at is None:
            at = (cursor[0] + 12 * scale, cursor[1] - 12 * scale)
        draw_tooltip(canvas, name, at[0], at[1], scale)
        return canvas.freeze()

    def test_the_tooltip_to_the_right_of_the_cursor_is_located_and_read(self):
        for scale in (2, 3, 4):
            with self.subTest(scale=scale):
                cursor = (300 * scale // 2, 200 * scale // 2)
                frame = self.frame("Iron Ingot", cursor, scale)
                rect, _ = locate_tooltip(frame, cursor, scale, self.reader(scale).line_height)
                self.assertIsNotNone(rect)
                name = read_hover_tooltip(frame, cursor, [self.reader(scale)], captured_at=1.0)
                self.assertEqual((name.ok, name.value), (True, "Iron Ingot"))

    def test_a_continuous_tinted_border_can_extend_beyond_the_text_on_both_sides(self):
        scale, name = 4, "Torch"
        reader = self.reader(scale)
        cursor = (636, 322)
        width = (len(name) * fx.ADVANCE + 2) * scale
        for x in (cursor[0] + 12 * scale, cursor[0] - 12 * scale - width):
            with self.subTest(x=x):
                canvas = fx.Canvas(1280, 720)
                expected = draw_tooltip(canvas, name, x, cursor[1] - 12 * scale, scale, full_width=True)
                frame = canvas.freeze()
                self.assertEqual(locate_tooltip(frame, cursor, scale, reader.line_height)[0], expected)
                result = read_hover_tooltip(frame, cursor, [reader], captured_at=1.0)
                self.assertEqual((result.ok, result.value), (True, name))

    def test_a_tooltip_flipped_to_the_left_or_clamped_vertically_is_still_found(self):
        scale, name = 2, "Iron Ingot"
        width = (len(name) * fx.ADVANCE + 2) * scale
        cursor = (1270, 200)
        left = (cursor[0] - 12 * scale - width, cursor[1] - 12 * scale)  # débordement à droite : passe à gauche
        flipped = read_hover_tooltip(self.frame(name, cursor, at=left), cursor, [self.reader()], captured_at=1.0)
        self.assertEqual(flipped.value, name)
        cursor = (300, 400)
        low = (cursor[0] + 12 * scale, cursor[1] - 40)  # cadre remonté : une autre hauteur
        shifted = read_hover_tooltip(self.frame(name, cursor, at=low), cursor, [self.reader()], captured_at=1.0)
        self.assertEqual(shifted.value, name)

    def test_no_frame_or_two_frames_or_a_far_frame_give_no_name(self):
        cursor = (300, 200)
        empty = fx.Canvas(1280, 720).freeze()
        rect, detail = locate_tooltip(empty, cursor, 2, self.reader().line_height)
        self.assertIsNone(rect)
        self.assertFalse(read_hover_tooltip(empty, cursor, [self.reader()], captured_at=1.0).ok)
        canvas = fx.Canvas(1280, 720)
        draw_tooltip(canvas, "Iron Ingot", cursor[0] + 24, cursor[1] - 24, 2)
        draw_tooltip(canvas, "Torch", cursor[0] + 24 + 1, cursor[1] + 40, 2)  # second cadre candidat, pas le même
        rect, detail = locate_tooltip(canvas.freeze(), cursor, 2, self.reader().line_height)
        self.assertIsNone(rect)
        self.assertIn("ambigu", detail)
        far = self.frame("Torch", cursor, at=(cursor[0] + 400, cursor[1] - 24))
        self.assertIsNone(locate_tooltip(far, cursor, 2, self.reader().line_height)[0])

    def test_two_frames_with_identical_horizontal_edges_are_ambiguous(self):
        cursor, scale = (420, 300), 4
        reader = self.reader(scale)
        x = cursor[0] + 12 * scale
        canvas = fx.Canvas(1280, 720)
        for y in (cursor[1] - 17 * scale, cursor[1] + 10 * scale):
            draw_tooltip(canvas, "Torch", x, y, scale, full_width=True)
        frame = canvas.freeze()
        rect, detail = locate_tooltip(frame, cursor, scale, reader.line_height)
        self.assertIsNone(rect)
        self.assertIn("ambigu", detail)
        self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)

    def test_a_blended_border_over_varied_neighbouring_icons_is_located_and_read(self):
        for scale in (2, 3, 4):
            reader = self.reader(scale)
            for seed in range(4):
                for name in ("Iron Ingot", "Torch"):
                    with self.subTest(scale=scale, seed=seed, name=name):
                        cursor = (150 * scale, 100 * scale)
                        canvas = noisy_canvas(320 * scale, 200 * scale, scale, seed)
                        at = (cursor[0] + 12 * scale, cursor[1] - 12 * scale)
                        expected = draw_blended_tooltip(canvas, name, *at, scale)
                        frame = canvas.freeze()
                        self.assertEqual(locate_tooltip(frame, cursor, scale, reader.line_height)[0], expected)
                        result = read_hover_tooltip(frame, cursor, [reader], captured_at=1.0)
                        self.assertEqual((result.ok, result.value), (True, name))

    def test_a_blended_border_over_empty_neighbours_is_unchanged(self):
        scale, cursor, name = 4, (636, 322), "Iron Ingot"
        for under in ((0, 0, 0), (139, 139, 139), (255, 255, 255)):
            with self.subTest(under=under):
                canvas = fx.Canvas(1280, 720, under)
                draw_blended_tooltip(canvas, name, cursor[0] + 12 * scale, cursor[1] - 12 * scale, scale)
                result = read_hover_tooltip(canvas.freeze(), cursor, [self.reader(scale)], captured_at=1.0)
                self.assertEqual((result.ok, result.value), (True, name))

    def test_a_false_frame_with_a_foreign_or_unblended_border_is_refused_over_icons(self):
        scale, cursor = 4, (636, 322)
        reader = self.reader(scale)
        x, y = cursor[0] + 12 * scale, cursor[1] - 12 * scale
        variants = {
            "green border": {"border_top": (0, 255, 0), "border_bottom": (0, 255, 0)},
            "opaque border": {"border_alpha": 255},
            "light border": {"border_alpha": 0xC0},
            "transparent background": {"background_alpha": 0x30},
            "orange background": {"background": (200, 100, 0)},
        }
        for label, options in variants.items():
            for seed in range(3):
                with self.subTest(label=label, seed=seed):
                    canvas = noisy_canvas(1280, 720, scale, seed)
                    draw_blended_tooltip(canvas, "Torch", x, y, scale, **options)
                    frame = canvas.freeze()
                    self.assertIsNone(locate_tooltip(frame, cursor, scale, reader.line_height)[0])
                    self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)

    def test_a_single_pixel_outside_the_blend_envelope_refuses_a_blended_frame(self):
        scale, cursor = 4, (636, 322)
        reader = self.reader(scale)
        x, y = cursor[0] + 12 * scale, cursor[1] - 12 * scale
        spots = {"top": (x + scale, y - 3 * scale), "left": (x - 3 * scale, y + scale),
                 "bottom": (x + scale, y + (fx.GLYPH_H + 1) * scale + scale)}
        for label, (px, py) in spots.items():
            with self.subTest(side=label):
                canvas = noisy_canvas(1280, 720, scale, 5)
                draw_blended_tooltip(canvas, "Torch", x, y, scale)
                canvas.rect(px, py, scale, scale, (120, 120, 120))
                frame = canvas.freeze()
                self.assertIsNone(locate_tooltip(frame, cursor, scale, reader.line_height)[0])

    def test_two_blended_frames_over_icons_are_ambiguous(self):
        scale, cursor = 4, (636, 322)
        reader = self.reader(scale)
        canvas = noisy_canvas(1280, 720, scale, 2)
        for y in (cursor[1] - 17 * scale, cursor[1] + 10 * scale):
            draw_blended_tooltip(canvas, "Torch", cursor[0] + 12 * scale, y, scale)
        frame = canvas.freeze()
        rect, detail = locate_tooltip(frame, cursor, scale, reader.line_height)
        self.assertIsNone(rect)
        self.assertIn("ambigu", detail)
        self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)

    def test_a_tooltip_with_a_second_line_or_a_wrong_color_is_not_read(self):
        cursor, scale = (300, 200), 4
        reader = self.reader(scale)
        x, y = cursor[0] + 12 * scale, cursor[1] - 12 * scale
        for second_line in (False, True):
            with self.subTest(second_line=second_line):
                canvas = fx.Canvas(1280, 720)
                gold = (255, 255, 85)
                ink = (252, 252, 252) if second_line else gold
                rect = draw_tooltip(canvas, "Iron Ingot", x, y, scale, full_width=True, ink=ink)
                if second_line:
                    canvas.rect(x - 3 * scale, rect.bottom + scale, rect.width + 4 * scale, scale, (27, 12, 27))
                    canvas.text(x, rect.bottom + scale, "Torch", scale)
                    canvas.rect(x - 3 * scale, rect.bottom + rect.height + scale,
                                rect.width + 4 * scale, scale, (29, 6, 62))
                gold_reader = TemplateGlyphReader(fx.fictive_font(), scale, style=TextStyle(gold, (62, 62, 62)))
                self.assertFalse(read_hover_tooltip(canvas.freeze(), cursor, [reader, gold_reader], captured_at=1.0).ok)

    def test_a_missing_altered_or_clipped_border_cannot_locate_a_tooltip(self):
        cursor, scale = (300, 200), 4
        reader = self.reader(scale)
        x, y = cursor[0] + 12 * scale, cursor[1] - 12 * scale
        for defect in ("top", "bottom", "left", "right", "clipped"):
            with self.subTest(defect=defect):
                width = x + (len("Torch") * fx.ADVANCE + 2) * scale if defect == "clipped" else 1280
                canvas = fx.Canvas(width, 720)
                expected = draw_tooltip(canvas, "Torch", x, y, scale, full_width=True)
                if defect != "clipped":
                    missing = {
                        "top": (x, y - 3 * scale, expected.width, scale),
                        "bottom": (x - 3 * scale, expected.bottom + scale, 1, 1),
                        "left": (x - 3 * scale, y + scale, 1, 1),
                        "right": (expected.right, y + scale, 1, 1),
                    }
                    canvas.rect(*missing[defect], (27, 12, 27))
                frame = canvas.freeze()
                self.assertIsNone(locate_tooltip(frame, cursor, scale, reader.line_height)[0])
                self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)

    def test_a_complete_frame_still_requires_exact_shadow_and_glyph_advance(self):
        cursor, scale = (300, 200), 4
        reader = self.reader(scale)
        x, y = cursor[0] + 12 * scale, cursor[1] - 12 * scale
        for defect in ("shadow", "advance"):
            with self.subTest(defect=defect):
                canvas = fx.Canvas(1280, 720)
                # L'espace final n'a aucun pixel d'encre et élargit la région d'un glyphe.
                name = "Torch " if defect == "advance" else "Torch"
                expected = draw_tooltip(canvas, name, x, y, scale, full_width=True)
                if defect == "shadow":
                    at = canvas.pixels.find(bytes((62, 62, 62)))
                    self.assertGreaterEqual(at, 0)
                    canvas.pixels[at:at + 3] = bytes((27, 12, 27))
                frame = canvas.freeze()
                self.assertEqual(locate_tooltip(frame, cursor, scale, reader.line_height)[0], expected)
                self.assertFalse(read_hover_tooltip(frame, cursor, [reader], captured_at=1.0).ok)

    def test_confirmation_by_name_agrees_only_on_an_exact_single_identifier(self):
        names = item_names_from_lang(LANG)
        ok = Field.valid("Iron Ingot", Source.SCREEN, 0.95, 1.0)
        self.assertTrue(confirm_item_name(IRON, ok, names).confirmed)
        mismatch = confirm_item_name(COBBLE, ok, names)
        self.assertEqual(mismatch.status, ConfirmStatus.MISMATCH)
        coal = Field.valid("Coal", Source.SCREEN, 0.95, 1.0)
        self.assertEqual(confirm_item_name("minecraft:coal", coal, names).status, ConfirmStatus.NAME_AMBIGUOUS)
        unknown = Field.valid("Mystery", Source.SCREEN, 0.95, 1.0)
        self.assertEqual(confirm_item_name(IRON, unknown, names).status, ConfirmStatus.NAME_UNKNOWN)
        hidden = Field.unknown(Quality.MASKED, 1.0, "absente")
        self.assertEqual(confirm_item_name(IRON, hidden, names).status, ConfirmStatus.TOOLTIP_UNREADABLE)

    def test_which_identities_need_the_tooltip_in_each_mode(self):
        def field(confidence, candidates=None, value=IRON):
            return Field.valid(value, Source.SCREEN, confidence, 1.0, "", candidates)
        templates, learned, crossed = field(0.9, (IRON,)), field(0.95, (IRON,)), field(1.0, (IRON,))
        multi = field(0.95, (IRON, COBBLE))
        for mode, expected in (("never", (False, False, False, False)), ("mutating", (True, False, False, False)),
                               ("ambiguous", (False, False, False, True))):
            with self.subTest(mode=mode):
                self.assertEqual(tuple(needs_tooltip_confirmation(f, mode) for f in (templates, learned, crossed,
                                                                                    multi)), expected)
        for mode in ("never", "mutating", "ambiguous"):
            self.assertFalse(needs_tooltip_confirmation(field(0.9, value=None), mode))  # pile vide : rien à confirmer
            self.assertFalse(needs_tooltip_confirmation(Field.unknown(Quality.UNREADABLE, 1.0, ""), mode))


# ---------------------------------------------------------------------------------------------------
# Confirmation avant un transfert (I4)
# ---------------------------------------------------------------------------------------------------

class ConfirmationTests(HoverCase):
    def test_the_source_pile_is_hovered_and_confirmed_before_the_single_click(self):
        self.open_parked()
        start = len(self.log)
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("done", "transfer_done"), result)
        events = self.log[start:]
        first_press = next(i for i, e in enumerate(events) if e[0] in ("button", "key"))
        moves = [e for e in events[:first_press] if e[0] == "point"]
        self.assertEqual(moves, [("point", *self.center(1))])  # un seul passage : l'infobulle est lue au même survol
        # tout ce qui précède le premier appui (touche ou bouton) est un déplacement ou une capture : jamais d'entrée
        self.assertTrue(all(e[0] in ("point", "grab", "focus") for e in events[:first_press]), events[:first_press])
        self.assertEqual(len(self.clicks()), 1)
        self.assertIn("tooltip_confirmed", [e.reason for e in self.hover_entries()])
        self.assertEqual(self.desktop.down, set())

    def test_the_catalogue_action_is_confirmed_through_the_engine(self):
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", TAKE, state)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertEqual(len(self.clicks()), 1)
        self.assertIn("tooltip_confirmed", [e.reason for e in self.hover_entries()])

    def test_the_catalogue_refuses_a_replacement_pile_in_the_resolved_slot(self):
        state = self.open_parked()
        parked_read = self.control._parked_read

        def replace_before_read():
            self.source.slots[1] = (COBBLE, 32)
            return parked_read()

        with patch.object(self.control, "_parked_read", side_effect=replace_before_read):
            outcome = self.engine.propose("transfer_exact", TAKE, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertIn("transfer_source_changed", outcome["reason"])
        self.assertEqual(self.source.slots[1], (COBBLE, 32))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.hover_entries(), [])
        self.assertIsNone(self.engine.pending)

    def test_an_inventory_change_between_the_read_and_the_click_is_never_concluded_on_nor_resent(self):
        # Une seule lecture complète précède le clic (10.77) : le changement d'une autre case pendant le survol n'est
        # plus relevé avant l'appui, comme pour un transfert sans confirmation. La preuve distincte ne conclut pas.
        state = self.open_parked()

        def add_stack(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.source.slots[2] = (IRON, 5)

        self.desktop.on_input = add_stack
        outcome = self.engine.propose("transfer_exact", TAKE, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("uncertain", "effect_unverified"), outcome)
        self.assertEqual(len(self.clicks()), 1)  # jamais de renvoi

    def test_the_operator_transfer_does_not_conclude_after_an_outside_change_during_the_hover(self):
        self.open_parked()

        def add_stack(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.source.slots[2] = (IRON, 5)

        self.desktop.on_input = add_stack
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.effect), ("suspended", "ambiguous"), result)
        self.assertEqual(len(self.clicks()), 1)

    def refused(self, reason, *, setup=None):
        self.open_parked()
        if setup is not None:
            setup()
        start = len(self.log)
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", reason), result)
        self.assertEqual(self.clicks(), [])
        self.assertEqual([e for e in self.log[start:] if e[0] in ("button", "key")], [])
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.control.stack_pending)
        return start

    def test_a_tooltip_naming_another_item_refuses_before_any_click(self):
        start = self.refused("tooltip_mismatch", setup=lambda: self.source.names.update({1: "Iron Ingot"}))
        # Un seul survol, puis un seul regarage après le refus (la case sous le pointeur n'est pas lisible).
        self.assertEqual([e for e in self.log[start:] if e[0] == "point"],
                         [("point", *self.center(1)), ("point", *self.source.park)])
        read, why = self.control._parked_read()
        self.assertIsNotNone(read, why)

    def test_an_ambiguous_name_refuses(self):
        names = {"item.minecraft.cobblestone": "Cobblestone", "item.minecraft.stone": "Cobblestone"}
        self.build(TemplateLike(self.profile), lang=names)
        self.refused("tooltip_name_ambiguous")

    def test_a_name_missing_from_the_language_file_refuses(self):
        self.refused("tooltip_name_unknown", setup=lambda: self.source.names.update({1: "Renamed Rock"}))

    def test_a_masked_or_absent_tooltip_refuses(self):
        self.refused("tooltip_unreadable", setup=lambda: setattr(self.source, "tooltips", False))

    def test_the_refusal_reaches_the_manager_with_its_reason(self):
        state = self.open_parked()
        self.source.names[1] = "Iron Ingot"
        outcome = self.engine.propose("transfer_exact", TAKE, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertIn("tooltip_mismatch", outcome["reason"])
        self.assertIn("minecraft:iron_ingot", outcome["reason"])
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.engine.pending)

    def test_without_a_language_file_the_confirmation_is_unavailable(self):
        self.build(TemplateLike(self.profile), lang=None)
        self.refused("confirmation_unavailable")

    def test_a_slot_that_changes_during_the_hover_is_refused(self):
        def swap(event):
            self.game(event)
            if event == ("point", *self.center(1)) and self.source.slots[1] == (COBBLE, 64):
                self.source.slots[1] = (COBBLE, 32)
        self.open_parked()
        self.desktop.on_input = swap
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "frames_discordant"), result)
        self.assertEqual(self.clicks(), [])

    def test_a_tooltip_that_appears_late_is_waited_for_without_moving_the_pointer(self):
        self.open_parked()
        self.source.tooltips = False
        real, seen = self.source.grab, []

        def late(*, not_before=0.0):
            at_cell = self.source.hovered() == 1
            seen.append(at_cell)
            if at_cell and seen.count(True) >= 3:  # absente sur les deux premières trames survolées
                self.source.tooltips = True
            return real(not_before=not_before)

        self.source.grab = late
        start = len(self.log)
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("done", "transfer_done"), result)
        self.assertEqual([e for e in self.log[start:] if e[0] == "point"][:1], [("point", *self.center(1))])
        self.assertGreaterEqual(seen.count(True), 3)  # plusieurs trames survolées, sans déplacement
        first_press = next(i for i, e in enumerate(self.log[start:]) if e[0] in ("button", "key"))
        self.assertEqual(len([e for e in self.log[start:][:first_press] if e[0] == "point"]), 1)
        self.assertEqual(len(self.clicks()), 1)
        self.assertIn("tooltip_confirmed", [e.reason for e in self.hover_entries()])

    def test_the_tooltip_is_read_on_the_hovered_frame_of_the_single_pass(self):
        self.open_parked()
        start = len(self.log)
        self.assertEqual(self.control.transfer_slot(1).status, "done")
        moves = [e for e in self.log[start:] if e[0] == "point"]
        self.assertEqual(moves[0], ("point", *self.center(1)))  # aucun point de stationnement avant le clic
        self.assertNotIn(("point", *self.source.park), moves[:1])
        entries = [e for e in self.hover_entries() if e.reason == "tooltip_confirmed"]
        self.assertEqual(len(entries), 1)

    def test_a_focus_lost_during_the_single_pass_refuses_without_click_and_releases(self):
        self.open_parked()
        self.desktop.lost_focus_at = time.monotonic()
        result = self.control.transfer_slot(1)
        self.assertEqual(result.status, "refused", result)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.control.stack_pending)

    def test_never_skips_the_hover_and_the_click_still_happens_once(self):
        self.build(TemplateLike(self.profile), identity=IdentityConfig(confirm_by_tooltip="never"))
        self.source.names[1] = "Iron Ingot"  # un survol, s'il avait lieu, désaccorderait
        self.open_parked()
        result = self.control.transfer_slot(1)
        self.assertEqual(result.status, "done", result)
        self.assertEqual(self.hover_entries(), [])
        self.assertEqual(len(self.clicks()), 1)

    def test_ambiguous_confirms_only_ambiguous_cases(self):
        self.build(TemplateLike(self.profile), identity=IdentityConfig(confirm_by_tooltip="ambiguous"))
        self.source.names[1] = "Iron Ingot"  # un survol, s'il avait lieu, désaccorderait
        self.open_parked()
        self.assertEqual(self.control.transfer_slot(1).status, "done")  # un seul gabarit : aucune confirmation
        self.assertEqual(self.hover_entries(), [])

    def test_ambiguous_does_confirm_when_several_templates_matched(self):
        self.build(TemplateLike(self.profile, extra=(TORCH,)), identity=IdentityConfig(confirm_by_tooltip="ambiguous"))
        self.source.names[1] = "Iron Ingot"
        self.open_parked()
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "tooltip_mismatch"), result)
        self.assertEqual(self.clicks(), [])

    def test_mutating_is_the_default_and_a_learned_identity_needs_no_hover(self):
        self.assertEqual(IdentityConfig().confirm_by_tooltip, "mutating")
        self.build(TemplateLike(self.profile, confidence=0.95))  # empreinte apprise (S4) : déjà confirmée par survol
        self.source.names[1] = "Iron Ingot"
        self.open_parked()
        self.assertEqual(self.control.transfer_slot(1).status, "done")
        self.assertEqual(self.hover_entries(), [])

    def test_an_anonymous_pile_is_not_hovered(self):
        self.build(FingerprintIconReader(IconGeometry(2), IconCalibration.empty(self.profile, IconGeometry(2)),
                                         profile=self.profile))
        self.open_parked()
        result = self.control.transfer_slot(1)  # pile anonyme (vignette et quantité), circuit inchangé
        self.assertEqual(self.hover_entries(), [])
        self.assertIn(result.status, ("done", "refused"))


# ---------------------------------------------------------------------------------------------------
# Circuit de validation du survol : curseur, arrêt, focus, relâchement
# ---------------------------------------------------------------------------------------------------

class HoverGuardTests(HoverCase):
    def test_a_hover_returns_the_tooltip_and_a_fresh_parked_read(self):
        self.open_parked()
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("done", "tooltip_read"), result)
        self.assertEqual(result.tooltip.value, "Cobblestone")
        self.assertEqual(result.read.observation.interface.value.value, "chest")
        self.assertFalse(result.read.needs_parking)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.points()[-1], ("point", *self.source.park))
        self.assertNotIn("coordinates", str(result.to_dict()))

    def test_a_failed_post_move_capture_is_refused_and_the_cursor_is_parked(self):
        self.open_parked()
        grab = self.source.grab

        def fail(not_before=0.0):
            if not_before and self.source.hovered() == 1:
                raise Uncertain("capture de survol indisponible")
            return grab(not_before=not_before)

        with patch.object(self.source, "grab", side_effect=fail):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "observation_failed"), result)
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual(self.clicks(), [])

    def test_a_hidden_cursor_on_the_post_move_frame_is_refused_and_parked(self):
        self.open_parked()
        grab = self.source.grab

        def hide(not_before=0.0):
            frame = grab(not_before=not_before)
            if not_before and self.source.hovered() == 1:
                return dataclasses.replace(frame, cursor=CursorState(False, None))
            return frame

        with patch.object(self.source, "grab", side_effect=hide):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "cursor_hidden"), result)
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual(self.clicks(), [])

    def test_an_observation_error_reading_the_tooltip_parks_the_cursor(self):
        self.open_parked()
        with patch("runtime.screen_control.read_hover_tooltip", side_effect=Uncertain("infobulle illisible")):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "tooltip_unreadable"), result)
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual(self.clicks(), [])

    def test_focus_loss_after_the_move_refuses_the_return_without_input(self):
        self.open_parked()
        since = len(self.points())

        def lose_focus(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.desktop.lost_focus_at = time.monotonic()

        self.desktop.on_input = lose_focus
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIn("focus_lost", result.detail)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_a_return_move_is_forbidden_after_the_menu_closes(self):
        self.open_parked()
        since = len(self.points())

        def close_menu(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.source.world = True

        self.desktop.on_input = close_menu
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIn("hover_menu_changed", result.detail)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_a_wrong_parking_point_is_refused_without_retry(self):
        self.open_parked()
        since = len(self.points())

        def land_elsewhere(event):
            self.game(event)
            if event == ("point", *self.source.park):
                self.source.cursor = CursorState(True, (self.source.park[0] + 30, self.source.park[1]))

        self.desktop.on_input = land_elsewhere
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual(self.clicks(), [])

    def test_an_emergency_stop_after_the_move_has_priority_over_parking(self):
        self.open_parked()
        since = len(self.points())

        def stop(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.desktop.stop_file = True

        self.desktop.on_input = stop
        with self.assertRaises(Stopped):
            self.control.hover_slot(1)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())

    def test_a_tooltip_covering_the_title_still_allows_the_return(self):
        self.open_parked()
        self.source.tooltips = False
        self.source.tooltip = True  # recouvre la bande du titre, à côté de l'intérieur de la case
        self.source.cursor = CursorState(True, self.center(1))
        masked = read_interface(self.source.fixture().frame, self.profile, captured_at=time.monotonic(),
                                cursor=self.source.cursor, font=self.observer.config.font)
        self.source.cursor = CursorState(True, self.source.park)
        self.assertTrue(masked.title_obscured)
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("done", "tooltip_unreadable"), result)
        self.assertEqual(self.points()[-1], ("point", *self.source.park))
        self.assertEqual(self.clicks(), [])

    BIG = ("Arrow of Swiftness", "W" * 40, "", "When Applied:", "+20 Speed", "x" * 30, "y", "z", "w", "q")

    def test_a_large_tooltip_hiding_the_menu_gives_its_name_once_the_menu_is_checked_again_after_the_return(self):
        self.open_parked()
        since, mark, seen = len(self.points()), len(self.log), len(self.control.journal)
        self.source.lines = self.BIG
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason, result.tooltip.value), ("done", "tooltip_read",
                                                                               "Arrow of Swiftness"), result)
        # un déplacement sur la case, un seul retour au point de stationnement, jamais de bouton ni de touche
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual([e for e in self.log[mark:] if e[0] in ("button", "key")], [])
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertFalse(result.read.needs_parking)
        reasons = [e.reason for e in list(self.control.journal)[seen:] if e.action == "hover"]
        self.assertIn("covered_menu_rechecked", reasons)
        self.assertLess(reasons.index("tooltip_read"), reasons.index("covered_menu_rechecked"))
        # le survol suivant, sans grande infobulle, suit le chemin ordinaire
        self.source.lines = None
        again = self.control.hover_slot(1)
        self.assertEqual((again.status, again.reason, again.tooltip.value), ("done", "tooltip_read", "Cobblestone"))
        self.assertNotIn("covered_menu_rechecked", [e.reason for e in list(self.control.journal)[-2:]])

    def test_a_menu_that_changed_after_the_return_rejects_the_name_read_under_the_tooltip(self):
        self.open_parked()
        since, mark = len(self.points()), len(self.log)
        self.source.lines = self.BIG

        def replace_pile(event):
            self.game(event)
            if event == ("point", *self.source.park):
                self.source.slots[1] = (IRON, 64)  # la pile survolée a changé pendant le survol

        self.desktop.on_input = replace_pile
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIn("hover_menu_changed", result.detail)
        self.assertIsNone(result.tooltip)
        self.assertIsNone(result.to_dict()["name"])
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual([e for e in self.log[mark:] if e[0] in ("button", "key")], [])
        self.assertEqual(self.clicks(), [])

    def test_a_menu_closed_after_the_return_rejects_the_name_read_under_the_tooltip(self):
        self.open_parked()
        self.source.lines = self.BIG

        def close_menu(event):
            self.game(event)
            if event == ("point", *self.source.park):
                self.source.world = True

        self.desktop.on_input = close_menu
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIsNone(result.tooltip)
        self.assertEqual(self.clicks(), [])

    def test_a_catalogue_transfer_is_refused_before_any_click_when_the_menu_changed_after_the_return(self):
        self.open_parked()
        self.source.lines = self.BIG

        def replace_pile(event):
            self.game(event)
            if event == ("point", *self.source.park) and self.source.slots[1] == (COBBLE, 64):
                self.source.slots[1] = (COBBLE, 32)

        self.desktop.on_input = replace_pile
        result = self.control.transfer_slot(1)
        self.assertEqual(result.status, "refused", result)
        self.assertEqual(self.clicks(), [])

    def test_two_tooltip_frames_refuse_the_name_and_park_the_pointer(self):
        self.open_parked()
        since, mark = len(self.points()), len(self.log)
        self.source.lines, self.source.second = self.BIG, 22
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_menu_changed"), result)
        self.assertIsNone(result.tooltip)
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual([e for e in self.log[mark:] if e[0] in ("button", "key")], [])
        self.source.second = None  # le même scénario à un seul cadre est lu : l'ambiguïté vient du second cadre
        self.assertEqual(self.control.hover_slot(1).reason, "tooltip_read")

    def test_an_unreadable_name_under_a_hiding_tooltip_refuses_the_hover_and_parks_the_pointer(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG
        unreadable = Field.unknown(Quality.MASKED, 1.0, "cadre d'infobulle non vérifié")
        with patch("runtime.screen_control.read_hover_tooltip", return_value=unreadable):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_menu_changed"), result)
        self.assertNotIn("Regarage non confirmé", result.detail)
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())

    def hover_frame_reading(self, **changes):
        """Patch de ``read_confirmation`` : la **première** trame survolée (curseur sur la case 1) est lue avec
        ``changes`` ; les autres trames, dont celle d'avant le déplacement, restent lues normalement."""
        real, seen = read_confirmation, []
        self.replaced = seen

        def reading(frame, profile, index, **options):
            item, interface = real(frame, profile, index, **options)
            if frame.cursor.client_xy is not None and index == 1 and not seen and self.cell_contains(frame, 1):
                seen.append(True)
                item = dataclasses.replace(item, **changes)
            return item, interface
        return patch("minecraftia.screen_click.read_confirmation", side_effect=reading)

    def cell_contains(self, frame, index):
        return self.source.hovered() == index and frame.cursor.client_xy == self.center(index)

    def test_a_hover_frame_read_as_the_world_or_another_screen_refuses_the_name(self):
        for interface in (Interface.WORLD, Interface.PAUSE, Interface.INVENTORY, Interface.CHAT):
            with self.subTest(interface=interface):
                if self.source.world:
                    self.open_parked()
                self.source.lines = self.BIG
                since = len(self.points())
                with self.hover_frame_reading(interface=interface):
                    result = self.control.hover_slot(1)
                self.assertTrue(self.replaced)
                self.assertEqual((result.status, result.reason), ("refused", "hover_menu_changed"), result)
                self.assertIsNone(result.tooltip)
                self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
                self.assertEqual(self.clicks(), [])

    def test_a_hover_frame_read_as_another_geometry_of_the_expected_menu_refuses_the_name(self):
        self.open_parked()
        self.source.lines = self.BIG
        for changes in ({"interface": Interface.CHEST, "menu_fingerprint": "autre-menu"},
                        {"interface": Interface.CHEST, "slot_centers": ((1, 1), (2, 2))}):
            with self.subTest(changes=changes), self.hover_frame_reading(**changes):
                result = self.control.hover_slot(1)
                self.assertTrue(self.replaced)
                self.assertEqual((result.status, result.reason), ("refused", "hover_menu_changed"), result)
                self.assertIsNone(result.tooltip)
                self.assertEqual(self.clicks(), [])

    def test_a_hover_frame_with_the_cursor_off_the_hovered_slot_refuses_the_name_and_parks(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG
        moved = (self.center(1)[0], self.center(1)[1] + 3 * self.source.scale * 18 * 2)
        grab = self.source.grab

        def drift(not_before=0.0):
            frame = grab(not_before=not_before)
            if not_before and self.source.hovered() == 1:  # trame prise après le déplacement vers la case
                return dataclasses.replace(frame, cursor=CursorState(True, moved))
            return frame

        with patch.object(self.source, "grab", side_effect=drift):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "cursor_outside_cell"), result)
        self.assertIsNone(result.tooltip)
        self.assertEqual(self.points()[since:], [("point", *self.center(1)), ("point", *self.source.park)])
        self.assertEqual(self.clicks(), [])

    def test_a_hover_frame_with_a_hidden_cursor_refuses_the_name(self):
        self.open_parked()
        self.source.lines = self.BIG
        grab = self.source.grab

        def hide(not_before=0.0):
            frame = grab(not_before=not_before)
            if not_before and self.source.hovered() == 1:
                return dataclasses.replace(frame, cursor=CursorState(False, None))
            return frame

        with patch.object(self.source, "grab", side_effect=hide):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "cursor_hidden"), result)
        self.assertIsNone(result.tooltip)
        self.assertEqual(self.clicks(), [])

    def test_a_window_that_lost_focus_or_changed_refuses_the_name_under_a_hiding_tooltip(self):
        self.open_parked()
        self.source.lines = self.BIG
        grab = self.source.grab

        def background(not_before=0.0):
            frame = grab(not_before=not_before)
            if not_before and self.source.hovered() == 1:
                return dataclasses.replace(frame, window=dataclasses.replace(frame.window, foreground=False))
            return frame

        with patch.object(self.source, "grab", side_effect=background):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_window_changed"), result)
        self.assertIsNone(result.tooltip)
        self.assertEqual(self.clicks(), [])

    def test_the_emergency_stop_after_a_hidden_menu_hover_sends_no_further_input(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG

        def stop(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.desktop.stop_file = True

        self.desktop.on_input = stop
        with self.assertRaises(Stopped):
            self.control.hover_slot(1)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())

    def test_without_a_visible_tooltip_frame_the_hidden_menu_does_not_allow_the_return(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG
        with patch("minecraftia.screen_click.has_tooltip_frame", return_value=False):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIn("hover_menu_changed", result.detail)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_a_large_tooltip_with_a_pointer_off_the_hovered_slot_allows_no_return(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG
        moved = (self.center(1)[0], self.center(1)[1] + 3 * self.source.scale * 18 * 2)
        grab = self.source.grab
        seen = []

        def drift(not_before=0.0):
            frame = grab(not_before=not_before)
            if not not_before and self.source.hovered() == 1:  # trame de garde du retour : hors de la case
                seen.append(True)
                return dataclasses.replace(frame, cursor=CursorState(True, moved))
            return frame

        with patch.object(self.source, "grab", side_effect=drift):
            result = self.control.hover_slot(1)
        self.assertTrue(seen)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_focus_loss_with_a_large_tooltip_sends_no_return_input(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG

        def lose_focus(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.desktop.lost_focus_at = time.monotonic()

        self.desktop.on_input = lose_focus
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertIn("focus_lost", result.detail)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_a_menu_closed_during_the_hover_forbids_the_return_whatever_the_tooltip_evidence(self):
        self.open_parked()
        since = len(self.points())
        self.source.lines = self.BIG

        def close_menu(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.source.world = True  # vue de jeu, curseur capturé : interface lue « monde »

        self.desktop.on_input = close_menu
        with patch("minecraftia.screen_click.has_tooltip_frame", return_value=True):
            result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "hover_not_parked"), result)
        self.assertEqual(self.points()[since:], [("point", *self.center(1))])
        self.assertEqual(self.clicks(), [])

    def test_a_carried_pile_forbids_the_hover_without_any_input(self):
        self.open_parked()
        self.assertEqual(self.control.pickup_slot(1).status, "done")
        since = len(self.log)
        result = self.control.hover_slot(27)
        self.assertEqual((result.status, result.reason), ("refused", "cursor_not_empty"), result)
        self.assertNoInput(since)

    def test_an_empty_slot_or_a_stale_read_is_refused_without_input(self):
        self.open_parked()
        since = len(self.log)
        self.assertEqual(self.control.hover_slot(0).status, "refused")  # case vide : pas de vignette
        read, _ = self.control._parked_read()
        time.sleep(1.6)
        stale = self.control.hover_slot(1, read=read)
        self.assertEqual((stale.status, stale.reason), ("refused", "stale_observation"))
        self.assertNoInput(since)

    def test_the_emergency_stop_before_the_move_raises_and_nothing_is_sent(self):
        self.open_parked()
        since = len(self.log)
        self.desktop.stop_file = True
        with self.assertRaises(Stopped):
            self.control.hover_slot(1)
        self.assertNoInput(since)
        self.assertEqual(self.desktop.down, set())

    def test_the_emergency_stop_during_a_confirmation_never_clicks(self):
        self.open_parked()
        self.desktop.stop_at = time.monotonic()
        try:  # l'arrêt levé pendant le déplacement du survol est un refus « stopped » (aucune entrée émise)
            result = self.control.transfer_slot(1)
        except Stopped:
            pass
        else:
            self.assertEqual((result.status, result.reason), ("refused", "stopped"), result)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())

    def test_a_focus_lost_before_the_move_refuses_the_hover_and_the_transfer(self):
        self.open_parked()
        self.desktop.lost_focus_at = time.monotonic()
        since = len(self.log)
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "focus_lost"), result)
        self.assertNoInput(since)
        transfer = self.control.transfer_slot(1)
        self.assertEqual(transfer.status, "refused")
        self.assertEqual(self.clicks(), [])

    def test_a_failed_move_releases_everything_and_tries_to_park_again(self):
        self.open_parked()
        self.desktop.fail_on, self.desktop.fail_mode = self.desktop.calls, "after"
        result = self.control.hover_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "send_failed"), result)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.points()[-1], ("point", *self.source.park))  # regarage tenté après l'échec
        self.assertIsNone(self.control.stack_pending)

    def test_no_hover_while_an_effect_is_pending_or_the_session_is_suspended(self):
        self.open_parked()
        self.control.suspended = "park:test"
        since = len(self.log)
        self.assertEqual(self.control.hover_slot(1).reason, "suspended")
        self.control.suspended = None
        self.assertNoInput(since)

    def test_the_hover_is_journaled_without_coordinates(self):
        self.open_parked()
        self.control.hover_slot(1)
        text = " ".join(f"{e.reason} {e.detail}" for e in self.hover_entries())
        self.assertIn("slot_hover", text)
        for point in (self.center(1), self.source.park):
            self.assertNotIn(str(point), text)
            self.assertNotIn(f"{point[0]}, {point[1]}", text)


# ---------------------------------------------------------------------------------------------------
# Apprentissage par survol (I5) : S3 -> S4, budgets, persistance
# ---------------------------------------------------------------------------------------------------

class LearningCase(HoverCase):
    def setUp(self):
        super().setUp()
        self.blank()

    def blank(self, **options):
        geometry = IconGeometry(self.profile.gui_scale.value)
        self.build(FingerprintIconReader(geometry, IconCalibration.empty(self.profile, geometry),
                                         profile=self.profile), **options)

    def calibrated(self):
        return len(self.observer.config.icons.calibration.items)

    def stored(self):
        icons = self.observer.config.icons
        path = calibration_path(self.temp.name, icons.calibration)
        return path, load_icon_reader(self.temp.name, self.profile)[0].calibration


class TestLearning(LearningCase):
    def test_the_unidentified_piles_are_learned_persisted_and_reused(self):
        self.open_parked()
        report = self.control.learn_by_hover()
        self.assertEqual((report.status, report.reason), ("done", "learned"), report)
        self.assertEqual(sorted(item for _, item in report.learned), sorted([COBBLE, IRON, TORCH]))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())
        path, reloaded = self.stored()
        self.assertTrue(path.is_file())
        self.assertEqual(len(reloaded.items), 3)
        self.assertEqual(self.points()[-1], ("point", *self.source.park))
        # réutilisation : lecture suivante identifiée, puis transfert sans nouveau survol (empreinte apprise)
        state = self.engine.observe()
        self.assertEqual(state.chest_slots[1], (COBBLE, 64))
        hovers = len(self.hover_entries())
        self.assertEqual(self.engine.propose("transfer_exact", TAKE, state)["status"], "confirmed")
        self.assertEqual(len(self.hover_entries()), hovers)
        # un nouveau processus relit la calibration persistée : les trois empreintes sont connues sans survol
        reader = load_icon_reader(self.temp.name, self.profile)[0]
        self.assertEqual(sorted(reader.calibration.items.values()), sorted([COBBLE, IRON, TORCH]))

    def test_the_per_read_limit_and_the_mission_budget_are_enforced(self):
        self.blank(identity=IdentityConfig(max_hover_per_read=2), hover_budget=3)
        self.open_parked()
        first = self.control.learn_by_hover()
        self.assertEqual(len(first.attempts), 2)
        self.assertEqual(first.budget_left, 1)
        second = self.control.learn_by_hover()
        self.assertEqual(len(second.attempts), 1)
        self.assertEqual(self.calibrated(), 3)
        self.control.reset_hover_budget()
        self.assertEqual(self.control.hover_left, 3)
        exhausted = self.control.learn_by_hover()
        self.assertEqual(exhausted.attempts, ())

    def test_an_exhausted_budget_hovers_nothing(self):
        self.blank(hover_budget=0)
        self.open_parked()
        since = len(self.log)
        report = self.control.learn_by_hover()
        self.assertEqual((report.status, report.reason), ("refused", "hover_budget_exhausted"))
        self.assertNoInput(since)

    def test_learning_can_be_disabled_by_the_mode_or_the_per_read_limit(self):
        for identity in (IdentityConfig(mode="templates"), IdentityConfig(mode="off"),
                         IdentityConfig(max_hover_per_read=0)):
            with self.subTest(identity=identity):
                self.blank(identity=identity)
                self.assertEqual(self.control.learn_by_hover().reason, "learning_disabled")

    def test_only_piles_of_the_relevant_quantity_are_hovered(self):
        self.open_parked()
        report = self.control.learn_by_hover({12})
        self.assertEqual([item for _, item in report.learned], [IRON])
        self.assertEqual(self.calibrated(), 1)

    def test_a_distinct_fingerprint_is_hovered_only_once_even_when_the_pile_repeats(self):
        self.source.slots[2] = (COBBLE, 64)
        self.open_parked()
        report = self.control.learn_by_hover({64})
        self.assertEqual(len(report.attempts), 1)

    def test_an_unreadable_tooltip_learns_nothing_and_writes_nothing(self):
        self.source.tooltips = False
        self.open_parked()
        report = self.control.learn_by_hover()
        self.assertEqual(report.learned, ())
        self.assertEqual({status for _, status in report.attempts}, {"tooltip_unreadable"})
        self.assertEqual(self.calibrated(), 0)
        self.assertFalse(any(Path(self.temp.name).glob("icons-*.json")))

    def test_an_ambiguous_or_unknown_name_learns_nothing(self):
        self.blank(lang={"item.minecraft.cobblestone": "Cobblestone", "item.minecraft.stone": "Cobblestone"})
        self.source.names[27] = "Mystery"
        self.open_parked()
        report = self.control.learn_by_hover({64, 12})
        self.assertEqual(report.learned, ())
        self.assertEqual({status for _, status in report.attempts}, {"name_ambiguous", "name_unknown"})
        self.assertEqual(self.calibrated(), 0)

    def test_an_unstable_pile_is_not_learned(self):
        self.open_parked()

        def swap(event):
            self.game(event)
            if event == ("point", *self.source.park) and self.source.slots[1] == (COBBLE, 64):
                self.source.slots[1] = (IRON, 64)  # même quantité, autre icône pendant le survol
        self.desktop.on_input = swap
        report = self.control.learn_by_hover({64})
        self.assertEqual(report.learned, ())
        self.assertEqual([status for _, status in report.attempts], ["unstable"])
        self.assertEqual(self.calibrated(), 0)

    def test_a_pile_replaced_only_during_the_hover_is_not_learned(self):
        self.open_parked()

        def swap(event):
            self.game(event)
            if event == ("point", *self.center(1)):
                self.source.slots[1] = (IRON, 64)
            elif event == ("point", *self.source.park):
                self.source.slots[1] = (COBBLE, 64)

        self.desktop.on_input = swap
        report = self.control.learn_by_hover({64})
        self.assertEqual(report.attempts, ((1, "hover_slot_changed"),), report)
        self.assertEqual(report.learned, ())
        self.assertEqual(self.calibrated(), 0)
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual(self.clicks(), [])

    def test_the_emergency_stop_interrupts_the_learning_and_releases_everything(self):
        self.open_parked()
        self.desktop.stop_file = True
        with self.assertRaises(Stopped):
            self.control.learn_by_hover()
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.calibrated(), 0)

    def test_a_calibration_that_cannot_be_written_keeps_the_reader_unchanged(self):
        blocker = Path(self.temp.name) / "occupied"
        blocker.write_text("fichier, pas un dossier", encoding="utf-8")
        self.observer.calibration_dir = str(blocker)
        self.open_parked()
        report = self.control.learn_by_hover({64})
        self.assertEqual(report.reason, "calibration_not_persisted")
        self.assertEqual(self.calibrated(), 0)

    def test_without_a_calibration_directory_or_names_the_learning_is_refused(self):
        self.blank(calibration_dir=False)
        self.open_parked()
        self.assertEqual(self.control.learn_by_hover().reason, "calibration_not_persisted")
        self.blank(lang=None)
        self.assertEqual(self.control.learn_by_hover().reason, "names_unavailable")

    def test_the_lazy_trigger_before_a_read_needs_the_relevant_quantity(self):
        self.open_parked()
        self.control.observe_idle()
        self.assertEqual(self.hover_entries(), [])  # aucune quantité désignée : aucun apprentissage automatique
        self.control.want_identification({12})
        self.control.observe_idle()
        self.assertEqual(self.calibrated(), 1)
        with self.assertRaises(Uncertain):
            self.control.want_identification({0})

    def test_the_session_commands_hover_and_learn_exist(self):
        from runtime.screen_control import SESSION_HELP

        self.assertTrue(any(line.startswith("hover") for line in SESSION_HELP))
        self.assertTrue(any(line.startswith("learn") for line in SESSION_HELP))


class ObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.source = TooltipSource(fx.RealClock(), SPEC)

    def observer(self, **options):
        return ScreenObserver(self.source, self.profile, fx.reader_config(self.profile), **options)

    def test_item_names_come_from_the_language_loader_and_are_memoised(self):
        calls = []

        def loader(language):
            calls.append(language)
            return LANG
        observer = self.observer(names_loader=loader)
        self.assertEqual(observer.item_names().ids("Iron Ingot"), (IRON,))
        observer.item_names()
        self.assertEqual(calls, [self.profile.language.value])
        with self.assertRaises(Uncertain):
            self.observer().item_names()
        with self.assertRaises(Uncertain):
            self.observer(names_loader=lambda _language: {}).item_names()

    def test_the_default_identity_settings_are_the_safe_ones(self):
        observer = self.observer()
        self.assertEqual((observer.identity_config.confirm_by_tooltip, observer.identity_config.max_hover_per_read),
                         ("mutating", 4))

    def test_adopting_a_calibration_persists_it_before_replacing_the_reader(self):
        geometry = IconGeometry(2)
        empty = IconCalibration.empty(self.profile, geometry)
        icons = FingerprintIconReader(geometry, empty, profile=self.profile)
        observer = ScreenObserver(self.source, self.profile, fx.reader_config(self.profile, icons=icons),
                                  calibration_dir=self.temp.name)
        learned = empty.with_item("0" * 32, COBBLE)
        observer.adopt_calibration(learned)
        self.assertIs(observer.config.icons.calibration, learned)
        self.assertEqual(load_icon_reader(self.temp.name, self.profile)[0].calibration.items, learned.items)
        with self.assertRaises(Uncertain):
            self.observer().adopt_calibration(learned)  # sans dossier ni lecteur d'empreintes
        other = IconCalibration("f" * 16, 2, geometry.key, {})
        with self.assertRaises(Uncertain):
            observer.adopt_calibration(other)  # autre profil : refusée, rien n'est écrit pour lui
        self.assertFalse(calibration_path(self.temp.name, other).exists())


class SequencerContractTests(HoverCase):
    def test_hover_requires_a_proven_empty_cursor_and_a_complete_parked_read(self):
        self.open_parked()
        read, _ = self.control._parked_read()
        sequencer = self.control._sequencer()
        with self.assertRaises(InputRefused):
            sequencer.hover(None, 1)
        with self.assertRaises(InputRefused):
            sequencer.hover(read, 99)


if __name__ == "__main__":
    unittest.main()
