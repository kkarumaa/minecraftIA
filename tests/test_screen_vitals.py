"""Lot A du chantier survie : santé, faim, air et armure lus par gabarits des sprites du client (``screen_vitals``).

Trames **synthétiques** (``vitals_fixtures``) aux échelles 2, 3 et 4 sur des fonds variés ; rien n'a été qualifié
dans Minecraft. Un test recompose les trames avec les vrais sprites du jar 1.20.6 quand il est présent (lecture
seule)."""

import sys
import unittest
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import vitals_fixtures as vf
from minecraftia.screen_observation import Quality, Source
from minecraftia.screen_text import PixelSheet
from minecraftia.screen_vitals import (
    SPRITE_NAMES,
    VitalsReading,
    VitalsSprites,
    build_vitals,
    hotbar_texture,
    read_vitals,
    sprite_path,
    vitals_dict,
)

SPRITES = vf.vitals_sprites()
JAR = Path("C:/Users/admin/AppData/Local/.ftba/bin/versions/1.20.6/1.20.6.jar")
INK = (235, 235, 235)


def read(scale=2, *, kind="plain", sprites=SPRITES, ink=(), frame=None, **options):
    frame = frame if frame is not None else vf.vitals_frame(scale, kind=kind, **options)
    return read_vitals(frame, scale, captured_at=10.0, sprites=sprites, ink=ink)


def values(reading):
    return tuple(item.value for item in (reading.health, reading.food, reading.air, reading.armor))


def edit(scale, painter, **options):
    """Trame des barres, retouchée par ``painter(pixels, gauche, droite, haut)`` (px d'interface)."""
    pixels = vf.background(320 * scale + scale // 2, 240 * scale + 1)
    vf.draw_vitals(pixels, scale, **options)
    left, right, top = vf.geometry(pixels.shape[1], pixels.shape[0], scale)
    painter(pixels, left, right, top)
    return vf.frame(pixels)


class ValuesTests(unittest.TestCase):
    def test_full_bars_at_every_scale_and_background(self):
        for scale in (2, 3, 4):
            for kind in ("plain", "noise", "bright", "stripes"):
                with self.subTest(scale=scale, kind=kind):
                    reading = read(scale, kind=kind)
                    self.assertEqual(values(reading), (20, 20, 20, 0))
                    self.assertEqual(reading.max_health, 20)
                    self.assertEqual(reading.problems, ())
                    self.assertEqual((reading.health.source, reading.armor.source, reading.air.source),
                                     (Source.SCREEN, Source.DERIVED, Source.DERIVED))

    def test_halves_and_partial_values(self):
        for scale in (2, 3, 4):
            for kind in ("plain", "noise"):
                with self.subTest(scale=scale, kind=kind):
                    reading = read(scale, kind=kind, health=13, food=7, armor=9, air=15)
                    self.assertEqual(values(reading), (13, 7, 15, 9))
                    self.assertTrue(all(item.source is Source.SCREEN for item in
                                        (reading.health, reading.food, reading.air, reading.armor)))

    def test_empty_values(self):
        reading = read(3, health=1, food=0, armor=20, air=1)
        self.assertEqual(values(reading), (1, 0, 1, 20))
        reading = read(2, health=2, food=1, armor=1, air=2)
        self.assertEqual(values(reading), (2, 1, 2, 1))

    def test_drowning_air_is_not_concluded_while_hearts_blink(self):
        # À 0 d'air, le jeu ne dessine aucune bulle, comme à l'air plein : limite documentée. Pendant le dégât de
        # noyade (cœurs clignotants), l'absence n'est pas conclue.
        drowning = read(2, health=9, display=11, blinking=True, air=0)
        self.assertEqual(drowning.health.value, 9)
        self.assertIsNone(drowning.air.value)
        self.assertEqual(drowning.air.quality, Quality.MASKED)
        self.assertEqual(read(2, health=9, air=0).air.value, 20)  # hors clignotement : indiscernable de l'air plein

    def test_vitals_dict_format(self):
        data = vitals_dict(read(2, health=13, food=7))
        self.assertEqual(data, {"health": 13, "food": 7, "air": 20, "armor": 0, "max_health": 20, "states": [],
                                "captured_at": 10.0})
        self.assertIsNone(vitals_dict(None))
        self.assertIsNone(vitals_dict(read(2, sprites=VitalsSprites())))


class OrderAndOffsetTests(unittest.TestCase):
    def test_offsets_within_range_are_accepted(self):
        for scale in (2, 4):
            with self.subTest(scale=scale):
                reading = read(scale, health=11, food=9, heart_dy={0: -2, 1: 1, 4: -1, 9: 1},
                               food_dy={0: 1, 3: -1, 9: -1})
                self.assertEqual(values(reading)[:2], (11, 9))

    def test_offset_out_of_range_makes_the_bar_unreadable(self):
        reading = read(2, heart_dy={3: 2})
        self.assertEqual(reading.health.quality, Quality.UNREADABLE)
        self.assertIsNone(reading.health.value)
        # cœurs non lus : l'absence d'armure et d'air n'est plus concluante
        self.assertEqual((reading.armor.quality, reading.air.quality), (Quality.MASKED, Quality.MASKED))

    def test_incoherent_order_is_unreadable(self):
        def swap(pixels, left, right, top):
            scale = 2
            a = pixels[top * scale:(top + 9) * scale, (left + 8 * 2) * scale:(left + 8 * 2 + 8) * scale].copy()
            b = pixels[top * scale:(top + 9) * scale, (left + 8 * 7) * scale:(left + 8 * 7 + 8) * scale].copy()
            pixels[top * scale:(top + 9) * scale, (left + 8 * 2) * scale:(left + 8 * 2 + 8) * scale] = b
            pixels[top * scale:(top + 9) * scale, (left + 8 * 7) * scale:(left + 8 * 7 + 8) * scale] = a
        reading = read(2, frame=edit(2, swap, health=10))
        self.assertEqual(reading.health.quality, Quality.UNREADABLE)
        self.assertIn("ordre", reading.health.evidence)

    def test_two_halves_are_unreadable(self):
        table = vf.sprites()

        def second_half(pixels, left, right, top):  # cuisse pleine remplacée par une moitié : deux moitiés
            vf.blit(pixels, table["food_empty"], right - 9 - 8 * 0, top, 2)
            vf.blit(pixels, table["food_half"], right - 9 - 8 * 0, top, 2)
        reading = read(2, frame=edit(2, second_half, food=7))
        self.assertEqual(reading.food.quality, Quality.UNREADABLE)

    def test_air_bubbles_must_be_contiguous_from_the_right(self):
        table = vf.sprites()

        def stray(pixels, left, right, top):
            vf.blit(pixels, table["air"], right - 9 - 8 * 7, top - 10, 2)
        reading = read(2, frame=edit(2, stray, air=8))
        self.assertEqual(reading.air.quality, Quality.UNREADABLE)
        self.assertIn("contiguës", reading.air.evidence)


class VariantTests(unittest.TestCase):
    def test_heart_variants_keep_the_value_and_publish_the_state(self):
        for prefix, state in (("poisoned_", "poisoned"), ("withered_", "withered"), ("frozen_", "frozen")):
            for hardcore in (False, True):
                with self.subTest(prefix=prefix, hardcore=hardcore):
                    reading = read(3, heart_type=prefix, hardcore=hardcore, health=15)
                    self.assertEqual(reading.health.value, 15)
                    expected = {state, "hardcore"} if hardcore else {state}
                    self.assertEqual(set(reading.states), expected)

    def test_blinking_hearts_count_only_the_current_health(self):
        reading = read(2, blinking=True, health=9, display=14)  # dégât : cœurs perdus clignotants
        self.assertEqual(reading.health.value, 9)
        self.assertIn("blinking", reading.states)
        healed = read(2, blinking=True, health=14, display=9)  # soin : clignotement sous les cœurs courants
        self.assertEqual(healed.health.value, 14)

    def test_hunger_effect_is_read_with_its_state(self):
        reading = read(2, food=11, hunger=True)
        self.assertEqual(reading.food.value, 11)
        self.assertIn("hunger_effect", reading.states)

    def test_mounted_food_is_unknown(self):
        reading = read(2, mounted=True)
        self.assertEqual(reading.health.value, 20)
        self.assertIsNone(reading.food.value)
        self.assertEqual(reading.food.quality, Quality.MASKED)
        self.assertIn("mounted", reading.states)
        self.assertIsNone(reading.armor.value)  # faim non lue : l'absence d'armure ne prouve rien
        self.assertIsNone(reading.air.value)

    def test_absorption_makes_health_unreadable(self):
        for absorption in (1, 4):
            with self.subTest(absorption=absorption):
                reading = read(2, absorption=absorption)
                self.assertIsNone(reading.health.value)
                self.assertIsNone(reading.max_health)
                self.assertIn("absorption", reading.health.evidence)
                self.assertIsNone(reading.armor.value)

    def test_absorbing_heart_on_the_first_row_is_unreadable(self):
        table = vf.sprites()

        def golden(pixels, left, right, top):
            vf.blit(pixels, table["heart/container"], left + 8 * 9, top, 2)
            vf.blit(pixels, table["heart/absorbing_full"], left + 8 * 9, top, 2)
        reading = read(2, frame=edit(2, golden, health=18))
        self.assertIsNone(reading.health.value)

    def test_identical_renders_with_different_values_are_ambiguous(self):
        table = vf.sprites()
        table["food_half"] = table["food_full"]  # pack qui dessine la moitié comme la pleine
        reading = read(2, sprites=VitalsSprites(table), food=7, table=vf.sprites())
        self.assertIsNone(reading.food.value)


class AbsenceTests(unittest.TestCase):
    @staticmethod
    def line_over(air, first, last, bottom):
        """Encre d'une ligne de F3 de 7 px, dernière rangée ``bottom`` px au-dessus du haut des cœurs, de ``first`` à
        ``last`` px d'interface depuis la gauche de la barre d'objets."""
        def ink(pixels, left, right, top):
            pixels[(top - bottom - 6) * 2:(top - bottom + 1) * 2, (left + first) * 2:(left + last) * 2] = INK
        return edit(2, ink, air=air)

    def test_f3_ink_over_the_upper_row_prevents_concluding_absence(self):
        frame = self.line_over(20, 0, 182, 5)
        reading = read(2, frame=frame, ink=(INK,))
        self.assertEqual((reading.health.value, reading.food.value), (20, 20))
        self.assertEqual((reading.armor.value, reading.air.value), (None, None))
        self.assertEqual((reading.armor.quality, reading.air.quality), (Quality.MASKED, Quality.MASKED))
        self.assertEqual(values(read(2, frame=frame)), (20, 20, 20, 0))  # sans encre déclarée : conclut

    def test_f3_line_just_above_the_upper_row_hides_nothing(self):
        # Mesuré en 1.20.6 (2752 x 1104, échelle 4) : la dernière ligne d'aide de F3 finit 2 px au-dessus des bulles.
        for air in (20, 12):
            reading = read(2, frame=self.line_over(air, 0, 182, 12), ink=(INK,))
            self.assertEqual((reading.air.value, reading.armor.value), (air, 0))

    def test_f3_line_over_the_first_bubbles_lost_only(self):
        # Le texte couvre la gauche de la rangée : la première place vide depuis la droite reste visible, ou non.
        self.assertEqual(read(2, frame=self.line_over(10, 0, 110, 5), ink=(INK,)).air.value, 10)
        self.assertIsNone(read(2, frame=self.line_over(18, 0, 110, 5), ink=(INK,)).air.value)

    def test_f3_text_over_the_hearts_makes_them_unreadable(self):
        def text(pixels, left, right, top):
            pixels[(top + 3) * 2:(top + 5) * 2, (left + 2) * 2:(left + 40) * 2] = INK
        reading = read(2, frame=edit(2, text), ink=(INK,))
        self.assertIsNone(reading.health.value)
        self.assertIsNone(reading.armor.value)

    def test_without_hearts_nothing_is_derived(self):
        def hide(pixels, left, right, top):
            pixels[(top - 3) * 2:(top + 12) * 2, (left - 2) * 2:(left + 84) * 2] = (34, 46, 40)
        reading = read(2, frame=edit(2, hide))
        self.assertEqual(reading.health.quality, Quality.MASKED)
        self.assertEqual(reading.food.value, 20)
        self.assertEqual((reading.armor.value, reading.air.value), (None, None))

    def test_bare_world_reads_nothing(self):
        frame = vf.frame(vf.background(640, 480, "noise"))
        reading = read_vitals(frame, 2, captured_at=1.0, sprites=SPRITES)
        self.assertFalse(reading.any_read)
        self.assertIsNone(vitals_dict(reading))

    def test_partial_armor_row_is_unreadable(self):
        def cover(pixels, left, right, top):
            pixels[(top - 12) * 2:(top) * 2, (left + 40) * 2:(left + 82) * 2] = (34, 46, 40)
        reading = read(2, frame=edit(2, cover, armor=6))
        self.assertEqual(reading.armor.quality, Quality.UNREADABLE)


class RobustnessTests(unittest.TestCase):
    def test_altered_icon_is_unreadable(self):
        def alter(pixels, left, right, top):
            y, x = (top + 3) * 2, (left + 8 * 4 + 4) * 2  # un texel du corps d'un cœur plein
            pixels[y:y + 2, x:x + 2] = (255, 120, 19)
        reading = read(2, frame=edit(2, alter))
        self.assertIsNone(reading.health.value)
        self.assertEqual(reading.health.quality, Quality.UNREADABLE)

    def test_non_uniform_texel_is_unreadable(self):
        def blur(pixels, left, right, top):
            y, x = (top + 3) * 3, (left + 8 * 2 + 4) * 3
            pixels[y, x] = (200, 19, 19)  # un seul pixel du bloc de 3 x 3
        reading = read(3, frame=edit(3, blur))
        self.assertIsNone(reading.health.value)

    def test_missing_sprites_disable_the_reading(self):
        reading = read(2, sprites=VitalsSprites())
        self.assertFalse(reading.any_read)
        self.assertEqual(len(reading.problems), 1)
        for bar in ("food_empty", "air_bursting", "armor_half", "heart/half"):
            with self.subTest(missing=bar):
                partial = read(2, sprites=vf.vitals_sprites(omit=(bar,)), health=13, food=7, armor=9, air=15)
                field = {"food_empty": partial.food, "air_bursting": partial.air, "armor_half": partial.armor,
                         "heart/half": partial.health}[bar]
                self.assertIsNone(field.value)

    def test_invalid_frame_or_scale_never_raises(self):
        frame = vf.vitals_frame(2)
        for scale in (0, -1, 2.0, None):
            with self.subTest(scale=scale):
                reading = read_vitals(frame, scale, captured_at=1.0, sprites=SPRITES)
                self.assertIsInstance(reading, VitalsReading)
                self.assertFalse(reading.any_read)
        self.assertFalse(read_vitals(object(), 2, captured_at=1.0, sprites=SPRITES).any_read)
        tiny = vf.frame(np.zeros((20, 30, 3), dtype=np.uint8))
        self.assertFalse(read_vitals(tiny, 2, captured_at=1.0, sprites=SPRITES).any_read)


class BuildTests(unittest.TestCase):
    def test_build_from_resources(self):
        table = vf.sprites()
        files = {sprite_path(name): name.encode() for name in table}
        files[sprite_path("air")] = b"x" * (1 << 17)  # trop gros : ignoré
        files[sprite_path("armor_full")] = b"bad"

        def decode(raw):
            if raw == b"bad":
                raise ValueError("illisible")
            sprite = table[raw.decode()]
            return PixelSheet(9, 9, 4, sprite.tobytes())
        built = build_vitals(files, decode)
        self.assertEqual(set(built.sprites), set(table) - {"air", "armor_full"})
        self.assertEqual(len(built.air), 0)
        self.assertEqual(len(built.armor), 0)
        self.assertEqual(len(build_vitals(files.get, decode).hearts), len(built.hearts))

    def test_wrong_size_and_rgb_sheets(self):
        table = vf.sprites()

        def decode(raw):
            if raw == b"big":
                return PixelSheet(16, 16, 4, bytes(16 * 16 * 4))
            return PixelSheet(9, 9, 3, table[raw.decode()][:, :, :3].tobytes())
        files = {sprite_path("heart/container"): b"big", sprite_path("armor_empty"): b"armor_empty"}
        built = build_vitals(files, decode)
        self.assertEqual(set(built.sprites), {"armor_empty"})
        self.assertTrue((built.sprites["armor_empty"][:, :, 3] == 255).all())  # RVB : opaque partout
        self.assertEqual(len(build_vitals({}, decode)), 0)

    def test_sprite_names_cover_the_documented_textures(self):
        for name in ("heart/container", "heart/full", "heart/half", "heart/poisoned_hardcore_full_blinking",
                     "food_empty", "food_full_hunger", "armor_empty", "air", "air_bursting"):
            self.assertIn(name, SPRITE_NAMES)
        self.assertEqual(sprite_path("air"), "assets/minecraft/textures/gui/sprites/hud/air.png")


@unittest.skipUnless(JAR.is_file(), "jar du client 1.20.6 absent")
class HotbarTextureTests(unittest.TestCase):
    def test_only_a_readable_rgba_texture_is_kept(self):
        sheet = PixelSheet(182, 22, 4, bytes(range(182)) * 22 * 4)
        self.assertEqual(hotbar_texture(lambda path: b"png", lambda raw: sheet).shape, (22, 182, 4))
        self.assertIsNone(hotbar_texture(lambda path: None, lambda raw: sheet))
        self.assertIsNone(hotbar_texture(lambda path: b"png", lambda raw: PixelSheet(182, 22, 3, bytes(182 * 22 * 3))))


class RealSpritesTests(unittest.TestCase):
    """Sprites réels du jar 1.20.6 (lecture seule) recomposés en trames synthétiques : la forme des gabarits et les
    recouvrements entre icônes voisines sont ceux du client ; le rendu en jeu reste à qualifier."""

    @classmethod
    def setUpClass(cls):
        from runtime.client_files import decode_png
        with zipfile.ZipFile(JAR) as archive:
            names = set(archive.namelist())
            cls.sprites = build_vitals(lambda path: archive.read(path) if path in names else None, decode_png)
        cls.table = cls.sprites.sprites

    def test_all_expected_sprites_are_found_and_unambiguous(self):
        self.assertEqual(len(self.sprites), len(SPRITE_NAMES))
        for bank in (self.sprites.food, self.sprites.armor, self.sprites.air, self.sprites.vehicle):
            self.assertTrue(all(item.value is not None for item in bank.items))
        # Seuls les cœurs gelés clignotants sont ambigus : leurs sprites clignotants sont ceux des cœurs ordinaires.
        ambiguous = [item for item in self.sprites.hearts.items if item.value is None]
        self.assertTrue(ambiguous)
        self.assertTrue(all({"frozen", "blinking"} <= item.states for item in ambiguous))

    def test_frozen_blinking_damage_is_unreadable(self):
        frame = vf.vitals_frame(2, table=self.table, heart_type="frozen_", blinking=True, health=9, display=14)
        self.assertIsNone(read(2, frame=frame, sprites=self.sprites).health.value)

    def test_real_sprites_round_trip(self):
        cases = ({}, {"health": 13, "food": 7, "armor": 9, "air": 15}, {"health": 1, "food": 0, "armor": 20, "air": 1},
                 {"heart_type": "withered_", "hardcore": True, "blinking": True, "health": 7, "display": 12,
                  "hunger": True, "heart_dy": {0: -2, 9: 1}, "food_dy": {1: -1, 2: 1}})
        expected = ((20, 20, 20, 0), (13, 7, 15, 9), (1, 0, 1, 20), (7, 20, None, 0))  # clignotement : air non conclu
        for scale in (2, 3, 4):
            for case, want in zip(cases, expected, strict=True):
                with self.subTest(scale=scale, case=case):
                    frame = vf.vitals_frame(scale, kind="noise", table=self.table, **case)
                    self.assertEqual(values(read(scale, frame=frame, sprites=self.sprites)), want)


if __name__ == "__main__":
    unittest.main()
