"""Lot ID1 : gabarits d'objets plats. Données synthétiques seulement, aucun asset Mojang."""

import io
import json
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from PIL import Image
from runtime.client_files import decode_png

import icon_fixtures as ic
import screen_fixtures as fx
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_icons import IconGeometry
from minecraftia.screen_observation import Quality
from minecraftia.screen_templates import (
    SILHOUETTE_TEXTURES,
    MatchStatus,
    ModelStatus,
    TemplateIconReader,
    TemplateSet,
    build_silhouettes,
    build_templates,
    items_from_model_paths,
    matches_silhouette,
    render_template,
    resolve_item_model,
)
from minecraftia.state import Uncertain

T = 50.0
BG = (139, 139, 139)
COAL, TORCH, TWIN_A, TWIN_B = "minecraft:coal", "minecraft:torch", "minecraft:twin_a", "minecraft:twin_b"


# ---------------------------------------------------------------------------------------------------
# Fabrication de PNG et de ressources
# ---------------------------------------------------------------------------------------------------

def png_bytes(image, **options):
    """PNG valide écrit par Pillow."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", **options)
    return buffer.getvalue()


def rgba_png(texels):
    return png_bytes(Image.fromarray(np.ascontiguousarray(texels, dtype=np.uint8), "RGBA"))


def palette4_png(indices, plte, trns):
    """PNG palette 4 bits (deux pixels par octet), avec transparence ``tRNS``."""
    image = Image.new("P", (len(indices[0]), len(indices)))
    image.putdata([index for line in indices for index in line])
    image.putpalette([value for rgb in plte for value in rgb])
    return png_bytes(image, bits=4, transparency=bytes(trns))


def blank():
    return np.zeros((16, 16, 4), dtype=np.uint8)


def coal_indices():
    """Motif 16 x 16 d'indices : 0 transparent, 1-3 gris. Forme de losange, déterministe."""
    return [[0 if abs(x - 7.5) + abs(y - 7.5) > 7 else 1 + (x * 3 + y) % 3 for x in range(16)] for y in range(16)]


COAL_PLTE = [(0, 0, 0), (30, 30, 30), (60, 62, 61), (90, 88, 92)]
COAL_TRNS = [0]


def coal_texels():
    out = blank()
    for y, line in enumerate(coal_indices()):
        for x, index in enumerate(line):
            if index:
                out[y, x] = (*COAL_PLTE[index], 255)
    return out


def torch_texels(seed=1):
    """RVBA : bâton opaque, flamme avec un texel semi-transparent."""
    out = blank()
    out[6:15, 7:9] = (120 + seed, 80, 40, 255)
    out[3:6, 7:9] = (250, 200 - seed, 40, 255)
    out[2, 7] = (250, 220, 90, 255)
    out[2, 8] = (250, 220, 90, 128)
    out[10:12, 5:7] = (200, 40 + seed, 40, 255)
    return out


def resources(models, textures):
    """Mapping chemin -> octets pour ``models`` (nom -> dict JSON) et ``textures`` (chemin -> octets)."""
    files = {}
    for name, model in models.items():
        namespace, _, path = name.rpartition(":")
        files[f"assets/{namespace or 'minecraft'}/models/{path}.json"] = json.dumps(model).encode()
    for name, data in textures.items():
        namespace, _, path = name.rpartition(":")
        files[f"assets/{namespace or 'minecraft'}/textures/{path}.png"] = data
    return files


def generated(texture, **extra):
    return {"parent": "minecraft:item/generated", "textures": {"layer0": texture}, **extra}


BASE_MODELS = {"item/generated": {"parent": "builtin/generated", "display": {}}}


def catalog(extra_models=None, extra_textures=None):
    models = {**BASE_MODELS, "item/coal": generated("minecraft:item/coal"),
              "item/torch": generated("minecraft:block/torch"), **(extra_models or {})}
    textures = {"item/coal": palette4_png(coal_indices(), COAL_PLTE, COAL_TRNS),
                "block/torch": rgba_png(torch_texels()), **(extra_textures or {})}
    return resources(models, textures)


def build(files, items):
    return build_templates(files, items, decode_png)


# ---------------------------------------------------------------------------------------------------
# Trames
# ---------------------------------------------------------------------------------------------------

@dataclass
class Frame:
    width: int
    height: int
    rgb: bytes


def slot_frame(texels, scale=2, background=BG, origin=(8, 6), count=None, tweak=None, canvas_bg=None):
    """Trame avec une icône rendue à l'échelle ``scale`` ; ``tweak(array)`` modifie les pixels ensuite."""
    width, height = origin[0] * 2 + 16 * scale, origin[1] * 2 + 16 * scale
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[:] = canvas_bg if canvas_bg is not None else background
    rect = Rect(origin[0], origin[1], 16 * scale, 16 * scale)
    if texels is not None:
        pixels[rect.y:rect.bottom, rect.x:rect.right] = render_template(texels, scale, background)
    if count:  # remplissage grossier de la zone de quantité (4..16, 8..16)
        pixels[rect.y + 9 * scale:rect.bottom, rect.x + 5 * scale:rect.right] = (255, 255, 255)
    if tweak:
        tweak(pixels, rect)
    return Frame(width, height, pixels.tobytes()), rect


def reader_for(files, items, scale=2, **kwargs):
    templates = build(files, items)
    return TemplateIconReader(templates, IconGeometry(scale), **kwargs), templates


def twin_catalog(twin):
    """Lecteur et gabarits de ``TWIN_A`` (le charbon) et ``TWIN_B`` (``twin``, ses texels modifiés)."""
    textures = {"item/twin_a": rgba_png(coal_texels()), "item/twin_b": rgba_png(twin)}
    models = {"item/twin_a": generated("item/twin_a"), "item/twin_b": generated("item/twin_b")}
    return reader_for(catalog(models, textures), [TWIN_A, TWIN_B])


def explain(reader, texels, scale=2, **frame_kwargs):
    frame, rect = slot_frame(texels, scale, **frame_kwargs)
    return reader.explain(frame, rect)


# ---------------------------------------------------------------------------------------------------
# Résolution de modèles
# ---------------------------------------------------------------------------------------------------

class ModelResolutionTests(unittest.TestCase):
    def test_flat_item_resolves_texture_through_parent_and_namespace(self):
        files = catalog()
        self.assertEqual(resolve_item_model(files, COAL).texture, "assets/minecraft/textures/item/coal.png")
        self.assertEqual(resolve_item_model(files, TORCH).texture, "assets/minecraft/textures/block/torch.png")

    def test_texture_variable_and_child_override(self):
        files = catalog({
            "item/base": {"parent": "builtin/generated", "textures": {"layer0": "item/old", "p": "#layer0"}},
            "item/child": {"parent": "minecraft:item/base", "textures": {"layer0": "#p2", "p2": "mod:item/new"}}})
        model = resolve_item_model(files, "minecraft:child")
        self.assertEqual((model.status, model.texture), (ModelStatus.FLAT, "assets/mod/textures/item/new.png"))

    def test_mod_namespace_item(self):
        files = resources({"mod:item/gem": {"parent": "minecraft:item/generated",
                                            "textures": {"layer0": "mod:item/gem"}}, **BASE_MODELS}, {})
        self.assertEqual(resolve_item_model(files, "mod:gem").texture, "assets/mod/textures/item/gem.png")

    def test_unknown_model_missing_parent_loop_and_depth(self):
        files = catalog({"item/orphan": {"parent": "minecraft:item/nowhere"},
                         "item/a": {"parent": "item/b"}, "item/b": {"parent": "item/a"}})
        self.assertEqual(resolve_item_model(files, "minecraft:ghost").status, ModelStatus.MODEL_MISSING)
        self.assertEqual(resolve_item_model(files, "minecraft:orphan").status, ModelStatus.PARENT_MISSING)
        self.assertEqual(resolve_item_model(files, "minecraft:a").status, ModelStatus.PARENT_LOOP)
        chain = {f"item/c{i}": {"parent": f"item/c{i + 1}"} for i in range(60)}
        self.assertEqual(resolve_item_model(catalog(chain), "minecraft:c0").status, ModelStatus.TOO_DEEP)

    def test_uncovered_kinds_are_reported_with_a_reason(self):
        files = catalog({
            "block/cube": {"elements": [{"from": [0, 0, 0], "to": [16, 16, 16]}]},
            "item/stone": {"parent": "minecraft:block/cube"},
            "item/chest": {"parent": "builtin/entity"},
            "item/clock": generated("minecraft:item/clock", overrides=[{"predicate": {"time": 0.1}, "model": "x"}]),
            "item/pack": generated("minecraft:item/bow", overrides=[
                {"predicate": {"pulling": 1}, "model": "x"}, {"predicate": {"custom_model_data": 1}, "model": "y"}]),
            "item/odd": generated("minecraft:item/bow", overrides={"predicate": {"pulling": 1}}),
            "item/potion": {"parent": "item/generated", "textures": {"layer0": "a", "layer1": "b"}},
            "item/empty": {"parent": "item/generated", "textures": {"particle": "a"}},
            "item/dangling": {"parent": "item/generated", "textures": {"layer0": "#nothing"}},
            "item/broken": {"parent": "item/generated", "textures": ["x"]},
            "item/traversal": generated("../../etc/passwd"),
            "item/leather_horse_armor": generated("item/lha")})
        expected = {"stone": ModelStatus.THREE_D, "chest": ModelStatus.SPECIAL, "clock": ModelStatus.DYNAMIC,
                    "pack": ModelStatus.DYNAMIC, "odd": ModelStatus.DYNAMIC,
                    "potion": ModelStatus.MULTILAYER, "empty": ModelStatus.NO_TEXTURE,
                    "dangling": ModelStatus.NO_TEXTURE, "broken": ModelStatus.INVALID,
                    "traversal": ModelStatus.INVALID, "leather_horse_armor": ModelStatus.CODE_TINTED}
        for name, status in expected.items():
            self.assertEqual(resolve_item_model(files, f"minecraft:{name}").status, status, name)

    def test_an_item_that_only_changes_while_used_is_flat_at_rest(self):
        """Vu en jeu : la canne à pêche, jamais reconnue, ne pouvait pas être tenue."""
        files = catalog({
            "item/fishing_rod": generated("minecraft:item/fishing_rod", overrides=[
                {"predicate": {"cast": 1}, "model": "item/fishing_rod_cast"}]),
            "item/bow": generated("minecraft:item/bow", overrides=[
                {"predicate": {"pulling": 1, "minecraft:pull": 0.65}, "model": "item/bow_pulling_1"}])})
        for name in ("fishing_rod", "bow"):
            self.assertEqual(resolve_item_model(files, f"minecraft:{name}").status, ModelStatus.FLAT, name)

    def test_a_variant_that_inherits_the_overrides_is_never_an_item(self):
        files = catalog({
            "item/fishing_rod": generated("minecraft:item/fishing_rod", overrides=[
                {"predicate": {"cast": 1}, "model": "item/fishing_rod_cast"}]),
            "item/fishing_rod_cast": {"parent": "item/fishing_rod", "textures": {"layer0": "item/fishing_rod_cast"}}})
        self.assertEqual(resolve_item_model(files, "minecraft:fishing_rod_cast").status, ModelStatus.DYNAMIC)

    def test_invalid_json_and_inputs(self):
        files = catalog()
        files["assets/minecraft/models/item/bad.json"] = b"{not json"
        files["assets/minecraft/models/item/list.json"] = b"[]"
        self.assertEqual(resolve_item_model(files, "minecraft:bad").status, ModelStatus.INVALID)
        self.assertEqual(resolve_item_model(files, "minecraft:list").status, ModelStatus.INVALID)
        for bad in ("coal", "Minecraft:coal", "minecraft:../x", 3):
            with self.assertRaises(Uncertain):
                resolve_item_model(files, bad)
        with self.assertRaises(Uncertain):
            resolve_item_model(42, COAL)

    def test_items_from_model_paths(self):
        paths = ["assets/minecraft/models/item/coal.json", "assets/mod/models/item/a/b.json",
                 "assets/minecraft/models/block/stone.json", "assets/minecraft/textures/item/coal.png"]
        self.assertEqual(items_from_model_paths(paths), ("minecraft:coal", "mod:a/b"))


class BuildTemplateTests(unittest.TestCase):
    def test_palette_4bit_and_rgba_png_become_templates(self):
        templates = build(catalog(), [COAL, TORCH])
        self.assertEqual(templates.items, (COAL, TORCH))
        np.testing.assert_array_equal(templates.template(COAL), coal_texels())
        np.testing.assert_array_equal(templates.template(TORCH), torch_texels())
        self.assertIsNone(templates.template("minecraft:nothing"))

    def test_32x32_texture_missing_invalid_animated_blank_are_skipped(self):
        big = np.zeros((32, 32, 4), dtype=np.uint8)
        big[:, :, 3] = 255
        files = catalog({"item/big": generated("item/big"), "item/lost": generated("item/lost"),
                         "item/junk": generated("item/junk"), "item/anim": generated("item/anim"),
                         "item/clear": generated("item/clear"), "item/strip": generated("item/strip")},
                        {"item/big": rgba_png(big), "item/junk": b"not a png", "item/anim": rgba_png(torch_texels()),
                         "item/clear": rgba_png(blank()), "item/strip": rgba_png(big[:, :16])})
        files["assets/minecraft/textures/item/anim.png.mcmeta"] = json.dumps({"animation": {}}).encode()
        templates = build(files, [COAL, "minecraft:big", "minecraft:lost", "minecraft:junk", "minecraft:anim",
                                  "minecraft:clear", "minecraft:strip"])
        self.assertEqual(templates.items, (COAL,))
        self.assertEqual({k: v.status for k, v in templates.skipped.items()}, {
            "minecraft:big": ModelStatus.TEXTURE_SIZE, "minecraft:lost": ModelStatus.TEXTURE_MISSING,
            "minecraft:junk": ModelStatus.TEXTURE_INVALID, "minecraft:anim": ModelStatus.ANIMATED,
            "minecraft:clear": ModelStatus.BLANK, "minecraft:strip": ModelStatus.TEXTURE_SIZE})

    def test_mcmeta_without_animation_is_not_animated(self):
        files = catalog()
        files["assets/minecraft/textures/item/coal.png.mcmeta"] = json.dumps({"texture": {"blur": True}}).encode()
        self.assertEqual(build(files, [COAL]).items, (COAL,))


# ---------------------------------------------------------------------------------------------------
# Identification
# ---------------------------------------------------------------------------------------------------

class TintedTests(unittest.TestCase):
    """Potion : liquide teinté sous une bouteille fixe. La teinte n'est pas connue, seulement unique."""

    POTION = "minecraft:potion"

    def setUp(self):
        self.shell, self.liquid = blank(), blank()
        self.shell[2:14, 3] = self.shell[2:14, 12] = self.shell[13, 3:13] = (200, 210, 220, 255)
        self.liquid[6:13, 4:12, :3] = np.arange(120, 176).reshape(7, 8, 1)
        self.liquid[6:13, 4:12, 3] = 255
        models = {"item/potion": {"parent": "item/generated", "textures": {"layer0": "item/overlay",
                                                                           "layer1": "item/bottle"}},
                  "item/glass_bottle": generated("item/bottle")}
        files = catalog(models, {"item/overlay": rgba_png(self.liquid), "item/bottle": rgba_png(self.shell)})
        self.reader, self.templates = reader_for(files, [self.POTION, "minecraft:glass_bottle", COAL])

    def drawn(self, tint):
        out = self.liquid.copy()
        out[..., :3] = np.round(self.liquid[..., :3] * np.array(tint) / 255.0)
        out[self.shell[..., 3] > 0] = self.shell[self.shell[..., 3] > 0]
        return out

    def test_any_single_tint_is_a_potion(self):
        for tint in ((152, 218, 192), (255, 153, 0), (56, 93, 198), (255, 255, 255)):
            with self.subTest(tint):
                match = explain(self.reader, self.drawn(tint))
                self.assertEqual((match.status, match.item), (MatchStatus.IDENTIFIED, self.POTION))

    def test_two_tints_a_changed_bottle_or_a_stained_background_are_not(self):
        two = self.drawn((255, 153, 0))
        two[6:9] = self.drawn((56, 93, 198))[6:9]
        bottle, stained = self.drawn((255, 153, 0)), self.drawn((255, 153, 0))
        bottle[5, 3, :3] = (150, 150, 150)
        stained[0, 0] = (120, 120, 120, 255)
        for label, texels in (("deux teintes", two), ("bouteille", bottle), ("fond", stained)):
            with self.subTest(label):
                self.assertEqual(explain(self.reader, texels).status, MatchStatus.UNKNOWN)

    def test_the_empty_bottle_keeps_its_own_name(self):
        self.assertEqual(explain(self.reader, self.shell).item, "minecraft:glass_bottle")

    def test_the_cache_keeps_the_two_layers(self):
        from runtime.identity_store import from_dict, to_dict
        kept = from_dict(json.loads(json.dumps(to_dict(self.templates, "0" * 16))), "0" * 16)
        self.assertEqual(set(kept.tinted), {self.POTION})
        for before, after in zip(self.templates.tinted[self.POTION], kept.tinted[self.POTION], strict=True):
            np.testing.assert_array_equal(before, after)


class IdentificationTests(unittest.TestCase):
    def setUp(self):
        self.files = catalog()
        self.reader, self.templates = reader_for(self.files, [COAL, TORCH])

    def test_identifies_at_integer_scales_two_three_and_four(self):
        for scale in (2, 3, 4):
            reader = TemplateIconReader(self.templates, IconGeometry(scale))
            for item, texels in ((COAL, coal_texels()), (TORCH, torch_texels())):
                frame, rect = slot_frame(texels, scale)
                field = reader.identify(frame, rect, captured_at=T)
                self.assertTrue(field.ok, (scale, item, field.evidence))
                self.assertEqual((field.value, field.confidence), (item, 0.9))

    def test_empty_slot_is_valid_none(self):
        frame, rect = slot_frame(None)
        field = self.reader.identify(frame, rect, captured_at=T)
        self.assertTrue(field.ok)
        self.assertIsNone(field.value)

    def test_quantity_zone_is_neutralised(self):
        frame, rect = slot_frame(coal_texels(), count=16)
        self.assertEqual(self.reader.identify(frame, rect, captured_at=T).value, COAL)

    def test_difference_outside_neutral_zone_is_not_hidden(self):
        def stain(pixels, rect):
            pixels[rect.y + 2:rect.y + 4, rect.x + 2:rect.x + 4] = (255, 0, 0)  # texel (1, 1), fond, hors zone
        match = explain(self.reader, coal_texels(), tweak=stain)
        self.assertNotEqual(match.status, MatchStatus.IDENTIFIED)

    def test_tolerance_three_accepted_and_four_refused(self):
        def shift(delta):
            def tweak(pixels, rect):
                x, y = rect.x + 7 * 2, rect.y + 7 * 2  # texel (7, 7), opaque
                pixels[y:y + 2, x:x + 2] = np.clip(pixels[y, x].astype(int) + delta, 0, 255).astype(np.uint8)
            return tweak
        self.assertEqual(explain(self.reader, coal_texels(), tweak=shift(3)).status, MatchStatus.IDENTIFIED)
        self.assertEqual(explain(self.reader, coal_texels(), tweak=shift(-3)).status, MatchStatus.IDENTIFIED)
        self.assertEqual(explain(self.reader, coal_texels(), tweak=shift(4)).status, MatchStatus.UNKNOWN)
        strict = TemplateIconReader(self.templates, IconGeometry(2), tolerance=4)
        self.assertEqual(explain(strict, coal_texels(), tweak=shift(4)).status, MatchStatus.IDENTIFIED)

    def test_silhouette_must_be_exact(self):
        def off_by_one(pixels, rect):  # texel transparent (0, 0) à un niveau du fond
            pixels[rect.y:rect.y + 2, rect.x:rect.x + 2] = (138, 139, 139)
        self.assertNotEqual(explain(self.reader, coal_texels(), tweak=off_by_one).status, MatchStatus.IDENTIFIED)

    def test_non_uniform_texel_is_refused(self):
        def split(pixels, rect):
            pixels[rect.y + 14, rect.x + 14] = (200, 10, 10)  # un seul pixel d'un texel (7, 7)
        match = explain(self.reader, coal_texels(), tweak=split)
        self.assertEqual(match.status, MatchStatus.UNREADABLE)
        self.assertIn("uniforme", match.detail)

    def test_non_integer_or_wrong_size_is_refused(self):
        with self.assertRaises(Uncertain):
            IconGeometry(2.5)
        with self.assertRaises(Uncertain):
            render_template(coal_texels(), 2.5, BG)
        frame, rect = slot_frame(coal_texels(), 2)
        for wrong in (Rect(rect.x, rect.y, 33, 32), Rect(rect.x, rect.y, 48, 48), Rect(0, 0, 4000, 4000)):
            self.assertEqual(self.reader.explain(frame, wrong).status, MatchStatus.UNREADABLE)
            self.assertFalse(self.reader.identify(frame, wrong, captured_at=T).ok)
        self.assertFalse(self.reader.identify(object(), rect, captured_at=T).ok)

    def test_unknown_icon_stays_unknown_with_reason(self):
        other = torch_texels(seed=40)
        match = explain(self.reader, other)
        self.assertEqual(match.status, MatchStatus.UNKNOWN)
        field = self.reader.identify(*slot_frame(other), captured_at=T)
        self.assertFalse(field.ok)
        self.assertEqual(field.quality, Quality.UNREADABLE)
        self.assertTrue(field.evidence)

    def test_hover_background_is_unknown_not_wrong(self):
        match = explain(self.reader, coal_texels(), background=(200, 200, 220))
        self.assertNotEqual(match.status, MatchStatus.IDENTIFIED)

    def test_semi_transparent_texel_compared_on_known_background(self):
        frame, rect = slot_frame(torch_texels())
        self.assertEqual(self.reader.explain(frame, rect).item, TORCH)
        wrong = torch_texels()
        wrong[2, 8] = (250, 220, 90, 40)  # autre alpha : mélange différent
        self.assertNotEqual(explain(self.reader, wrong).status, MatchStatus.IDENTIFIED)


class AmbiguityTests(unittest.TestCase):
    def pair(self, delta_pixels):
        twin = coal_texels()
        for i in range(delta_pixels):
            twin[4 + i // 2, 6 + i % 2, :3] = (200, 30, 30)
        return twin_catalog(twin), twin

    def test_identical_templates_are_ambiguous_and_listed(self):
        (reader, _), _ = self.pair(0)
        match = explain(reader, coal_texels())
        self.assertEqual((match.status, match.candidates), (MatchStatus.AMBIGUOUS, (TWIN_A, TWIN_B)))
        field = reader.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertFalse(field.ok)
        self.assertIn("identity_ambiguous", field.evidence)
        self.assertEqual(dict(reader.indistinguishable()), {TWIN_A: (TWIN_B,), TWIN_B: (TWIN_A,)})
        self.assertEqual(reader.identifiable_items(), ())

    def test_pair_differing_by_three_pixels_is_distinguished(self):
        (reader, _), twin = self.pair(3)
        self.assertEqual(explain(reader, coal_texels()).item, TWIN_A)
        self.assertEqual(explain(reader, twin).item, TWIN_B)
        self.assertEqual(dict(reader.indistinguishable()), {})
        self.assertEqual(reader.identifiable_items(), (TWIN_A, TWIN_B))

    def test_pair_differing_only_by_tolerance_sized_amount_is_ambiguous(self):
        twin = coal_texels()
        twin[7, 7, :3] = twin[7, 7, :3] + 3
        reader, _ = twin_catalog(twin)
        self.assertEqual(explain(reader, coal_texels()).status, MatchStatus.AMBIGUOUS)

    def twins_differing_in_zone(self, color):
        twin = coal_texels()
        twin[12, 8, :3] = color  # dans la zone de quantité (4..16, 8..16)
        return twin_catalog(twin)[0]

    def test_difference_hidden_under_a_possible_digit_is_ambiguous(self):
        reader = self.twins_differing_in_zone((255, 255, 255))  # blanc : pourrait être un chiffre de quantité
        # asymétrique : le jumeau au texel blanc peut passer pour l'autre (chiffre), pas l'inverse
        self.assertEqual(dict(reader.indistinguishable()), {TWIN_B: (TWIN_A,)})
        twin = coal_texels()
        twin[12, 8, :3] = (255, 255, 255)
        self.assertEqual(explain(reader, twin).status, MatchStatus.AMBIGUOUS)
        self.assertEqual(explain(reader, coal_texels()).item, TWIN_A)

    def test_difference_in_quantity_zone_that_no_overlay_could_draw_is_distinguished(self):
        reader = self.twins_differing_in_zone((10, 200, 10))  # ni chiffre ni ombre : le texel est expliqué par l'objet
        self.assertEqual(dict(reader.indistinguishable()), {})
        self.assertEqual(explain(reader, coal_texels()).item, TWIN_A)

    def test_distinct_items_have_empty_table(self):
        reader, _ = reader_for(catalog(), [COAL, TORCH])
        self.assertEqual(dict(reader.indistinguishable()), {})
        with self.assertRaises(Uncertain):
            reader.held().indistinguishable()


def bottle_texels():
    """Bouteille de verre : contour opaque gris, intérieur transparent (le liquide d'une potion s'y ajoute)."""
    out = blank()
    out[2, 7:9] = (200, 210, 215, 255)  # goulot
    out[3:5, 6:10] = (190, 200, 210, 255)
    for y in range(8, 14):  # panse, contour seul
        out[y, 5:11] = (190, 200, 210, 255)
        out[y, 6:10] = (0, 0, 0, 0)
    out[14, 5:11] = (190, 200, 210, 255)
    return out


def liquid(texels, rows, color=(124, 175, 198)):
    """Couche teintée d'une potion : opaque dans l'intérieur de la panse, sur ``rows``."""
    out = texels.copy()
    for y in rows:
        out[y, 6:10] = (*color, 255)
    return out


class TintedLayerTests(unittest.TestCase):
    """Fausse identification d'une potion lue ``glass_bottle`` : la panse (liquide) tombait dans la zone de quantité,
    neutralisée, alors que la couche teintée y ajoute des texels que le gabarit n'explique pas."""

    BOTTLE = "minecraft:glass_bottle"

    def setUp(self):
        textures = {"item/glass_bottle": rgba_png(bottle_texels())}
        models = {"item/glass_bottle": generated("minecraft:item/glass_bottle")}
        self.reader, _ = reader_for(catalog(models, textures), [self.BOTTLE, COAL])

    def test_the_bottle_with_a_tinted_liquid_is_not_the_bottle(self):
        for scale in (2, 3, 4):
            with self.subTest(scale=scale):
                reader = TemplateIconReader(self.reader.templates, IconGeometry(scale))
                self.assertEqual(explain(reader, bottle_texels(), scale=scale).item, self.BOTTLE)
                match = explain(reader, liquid(bottle_texels(), range(9, 13)), scale=scale)
                self.assertEqual(match.status, MatchStatus.UNKNOWN)
                self.assertIsNone(match.item)
                field = reader.identify(*slot_frame(liquid(bottle_texels(), range(9, 13)), scale), captured_at=T)
                self.assertFalse(field.ok)
                self.assertIsNone(field.value)
        outside = explain(self.reader, liquid(bottle_texels(), range(5, 8)))  # teinte hors de la zone de quantité
        self.assertEqual(outside.status, MatchStatus.UNKNOWN)
        # liquide blanc : texels compatibles avec un chiffre, mais ceux hors de la zone de quantité ne le sont pas
        white = explain(self.reader, liquid(bottle_texels(), range(5, 13), color=(255, 255, 255)))
        self.assertEqual(white.status, MatchStatus.UNKNOWN)

    def test_the_bottle_with_a_count_or_a_durability_bar_is_still_identified(self):
        self.assertEqual(explain(self.reader, bottle_texels(), count=True).item, self.BOTTLE)

        def bar(pixels, rect):
            scale = rect.width // 16
            pixels[rect.y + 13 * scale:rect.y + 15 * scale, rect.x + 2 * scale:rect.x + 14 * scale] = (0, 0, 0)
            pixels[rect.y + 13 * scale:rect.y + 14 * scale, rect.x + 2 * scale:rect.x + 9 * scale] = (170, 255, 0)

        self.assertEqual(explain(self.reader, bottle_texels(), tweak=bar).item, self.BOTTLE)


class HeldStackTests(unittest.TestCase):
    def setUp(self):
        self.reader, self.templates = reader_for(catalog(), [COAL, TORCH], min_opaque=8)

    def test_held_stack_on_unknown_background(self):
        rng = np.random.default_rng(7)
        held = self.reader.held()
        for item, texels in ((COAL, coal_texels()), (TORCH, torch_texels())):
            def paint(pixels, rect, texels=texels):
                opaque = np.repeat(np.repeat(texels[:, :, 3] > 0, 2, axis=0), 2, axis=1)
                noise = rng.integers(0, 256, size=pixels[rect.y:rect.bottom, rect.x:rect.right].shape, dtype=np.uint8)
                region = pixels[rect.y:rect.bottom, rect.x:rect.right]
                region[~opaque] = noise[~opaque]  # le monde derrière : bruit
                semi = np.repeat(np.repeat((texels[:, :, 3] > 0) & (texels[:, :, 3] < 255), 2, axis=0), 2, axis=1)
                region[semi] = noise[semi]
            match = explain(held, texels, background=(0, 0, 0), tweak=paint)
            self.assertEqual((match.status, match.item), (MatchStatus.IDENTIFIED, item), match.detail)

    def test_held_reader_does_not_report_empty(self):
        match = explain(self.reader.held(), None)
        self.assertNotEqual(match.status, MatchStatus.EMPTY)

    def test_held_stack_with_too_few_opaque_or_too_many_semi_texels_is_insufficient(self):
        sparse = blank()
        sparse[4, 4] = (9, 9, 9, 255)
        sparse[5, 4] = (9, 9, 9, 255)
        veil = torch_texels()
        veil[0:10, 0:2] = (80, 80, 255, 100)  # 20 texels semi-transparents
        for name, texels in (("dot", sparse), ("veil", veil)):
            with self.subTest(name):
                textures = {f"item/{name}": rgba_png(texels)}
                reader, _ = reader_for(catalog({f"item/{name}": generated(f"item/{name}")}, textures),
                                       [f"minecraft:{name}"])
                match = explain(reader.held(), texels, background=(0, 0, 0))
                self.assertEqual(match.status, MatchStatus.INSUFFICIENT)  # un seul gabarit : jamais ambigu
                if name == "dot":
                    self.assertFalse(
                        reader.held().identify(*slot_frame(texels, background=(0, 0, 0)), captured_at=T).ok)

    def test_held_corrupt_opaque_texel_is_refused(self):
        def bad(pixels, rect):
            pixels[rect.y + 14:rect.y + 16, rect.x + 14:rect.x + 16] = (250, 0, 250)
        match = explain(self.reader.held(), coal_texels(), tweak=bad)
        self.assertNotEqual(match.status, MatchStatus.IDENTIFIED)


class HeldHollowTemplateTests(unittest.TestCase):
    """Pile portée (fond inconnu) : un gabarit à contour fermé n'est jamais rendu, car une couche ajoutée dans le
    contour (liquide d'une potion) ne s'y verrait pas ; un gabarit sans contour fermé reste identifié."""

    BOTTLE = "minecraft:glass_bottle"

    @staticmethod
    def closed_bottle():
        """Bouteille au contour fermé (goulot compris), comme celle du jeu : l'intérieur est enclos."""
        out = bottle_texels()
        out[5:8, 6] = out[5:8, 9] = (190, 200, 210, 255)
        return out

    def setUp(self):
        textures = {"item/glass_bottle": rgba_png(self.closed_bottle())}
        models = {"item/glass_bottle": generated("minecraft:item/glass_bottle")}
        self.reader, self.templates = reader_for(catalog(models, textures), [self.BOTTLE, COAL, TORCH], min_opaque=8)

    def held_read(self, texels, seed=3):
        rng = np.random.default_rng(seed)

        def paint(pixels, rect):  # le monde derrière : bruit hors des texels opaques du dessin
            region = pixels[rect.y:rect.bottom, rect.x:rect.right]
            opaque = np.repeat(np.repeat(texels[:, :, 3] > 0, 2, axis=0), 2, axis=1)
            noise = rng.integers(0, 256, size=region.shape, dtype=np.uint8)
            region[~opaque] = noise[~opaque]
        return explain(self.reader.held(), texels, background=(0, 0, 0), tweak=paint)

    def test_hollow_counts_only_enclosed_non_opaque_texels(self):
        counts = dict(zip(self.templates.items, (int(n) for n in self.templates.hollow()), strict=True))
        self.assertGreater(counts[self.BOTTLE], 0)
        self.assertEqual((counts[COAL], counts[TORCH]), (0, 0))

    def test_the_empty_held_bottle_is_no_longer_identified(self):
        match = self.held_read(self.closed_bottle())
        self.assertEqual(match.status, MatchStatus.INSUFFICIENT)
        self.assertEqual(match.candidates, (self.BOTTLE,))
        field = self.reader.held().identify(*slot_frame(self.closed_bottle(), background=(0, 0, 0)), captured_at=T)
        self.assertFalse(field.ok)
        self.assertIsNone(field.value)

    def test_the_held_bottle_with_a_liquid_outside_its_silhouette_is_never_the_bottle(self):
        for rows in (range(9, 13), range(9, 14), range(5, 8)):
            with self.subTest(rows=list(rows)):
                match = self.held_read(liquid(self.closed_bottle(), rows))
                self.assertNotEqual(match.status, MatchStatus.IDENTIFIED)
                self.assertIsNone(match.item)

    def test_held_flat_items_without_enclosed_texels_are_unchanged(self):
        self.assertEqual(self.held_read(coal_texels()).item, COAL)
        self.assertEqual(self.held_read(torch_texels()).item, TORCH)

    def test_the_slot_reader_still_identifies_the_bottle(self):
        self.assertEqual(explain(self.reader, self.closed_bottle()).item, self.BOTTLE)


class LearnedDisagreementTests(unittest.TestCase):
    """Désaccord avec une empreinte apprise (S4) : inconnu, jamais l'un des deux."""

    def learned_reader(self, item, texels, scale=2):
        return ic.learned_reader(item, *slot_frame(texels, scale), scale)

    def test_agreement_is_cross_checked(self):
        reader, templates = reader_for(catalog(), [COAL, TORCH])
        both = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader(COAL, coal_texels()))
        field = both.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.value, field.confidence), (COAL, 1.0))

    def test_disagreement_is_unknown_with_reason(self):
        _, templates = reader_for(catalog(), [COAL, TORCH])
        both = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader(TORCH, coal_texels()))
        field = both.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertFalse(field.ok)
        self.assertIn("identity_conflict", field.evidence)
        self.assertIsNone(field.value)

    def test_learned_resolves_ambiguity_only_when_consistent(self):
        twin = {"item/twin_a": rgba_png(coal_texels()), "item/twin_b": rgba_png(coal_texels())}
        models = {"item/twin_a": generated("item/twin_a"), "item/twin_b": generated("item/twin_b")}
        _, templates = reader_for(catalog(models, twin), [TWIN_A, TWIN_B])
        frame, rect = slot_frame(coal_texels())
        consistent = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader(TWIN_B, coal_texels()))
        field = consistent.identify(frame, rect, captured_at=T)
        self.assertEqual((field.value, field.confidence), (TWIN_B, 0.95))
        foreign = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader(COAL, coal_texels()))
        self.assertIn("identity_conflict", foreign.identify(frame, rect, captured_at=T).evidence)

    def test_learned_alone_covers_what_templates_do_not(self):
        _, templates = reader_for(catalog(), [COAL, TORCH])
        unknown = torch_texels(seed=40)
        both = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader("minecraft:stone", unknown))
        field = both.identify(*slot_frame(unknown), captured_at=T)
        self.assertEqual((field.value, field.confidence), ("minecraft:stone", 0.95))

    def test_empty_slot_ignores_learned_reader(self):
        _, templates = reader_for(catalog(), [COAL])
        both = TemplateIconReader(templates, IconGeometry(2), learned=self.learned_reader(COAL, coal_texels()))
        field = both.identify(*slot_frame(None), captured_at=T)
        self.assertTrue(field.ok)
        self.assertIsNone(field.value)


class CandidatesTests(unittest.TestCase):
    """Lot ID3 : ``Field.candidates`` porte l'ensemble complet des gabarits qui correspondent, pour le moteur."""

    def test_identified_unknown_ambiguous_and_unreadable_cases_report_their_candidates(self):
        reader, _ = reader_for(catalog(), [COAL, TORCH])
        identified = reader.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((identified.value, identified.candidates), (COAL, (COAL,)))
        unknown = reader.identify(*slot_frame(torch_texels(seed=40)), captured_at=T)
        self.assertEqual((unknown.value, unknown.candidates), (None, ()))  # lue, aucun gabarit
        frame, rect = slot_frame(coal_texels())
        unreadable = reader.identify(frame, Rect(rect.x, rect.y, rect.width + 1, rect.height), captured_at=T)
        self.assertIsNone(unreadable.candidates)  # S1 sans avis : jamais confondu avec « aucun gabarit »
        twin = {"item/twin_a": rgba_png(coal_texels()), "item/twin_b": rgba_png(coal_texels())}
        models = {"item/twin_a": generated("item/twin_a"), "item/twin_b": generated("item/twin_b")}
        both, _ = reader_for(catalog(models, twin), [TWIN_A, TWIN_B])
        ambiguous = both.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((ambiguous.value, ambiguous.candidates), (None, (TWIN_A, TWIN_B)))

    def test_candidates_survive_the_learned_reader_and_name_both_sides_of_a_conflict(self):
        helper = LearnedDisagreementTests()
        _, templates = reader_for(catalog(), [COAL, TORCH])
        agree = TemplateIconReader(templates, IconGeometry(2), learned=helper.learned_reader(COAL, coal_texels()))
        self.assertEqual(agree.identify(*slot_frame(coal_texels()), captured_at=T).candidates, (COAL,))
        conflict = TemplateIconReader(templates, IconGeometry(2), learned=helper.learned_reader(TORCH, coal_texels()))
        field = conflict.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.ok, field.candidates), (False, (COAL, TORCH)))
        alone = TemplateIconReader(templates, IconGeometry(2),
                                   learned=helper.learned_reader("minecraft:stone", torch_texels(seed=40)))
        field = alone.identify(*slot_frame(torch_texels(seed=40)), captured_at=T)
        self.assertEqual((field.value, field.candidates), ("minecraft:stone", ()))

    def test_the_reasons_the_engine_reads_come_from_the_real_reader_output(self):
        from minecraftia.screen_observation import unidentified_reason

        reader, _ = reader_for(catalog(), [COAL, TORCH])
        unknown = reader.identify(*slot_frame(torch_texels(seed=40)), captured_at=T)
        self.assertEqual(unidentified_reason(unknown), "unmatched")
        twin = {"item/twin_a": rgba_png(coal_texels()), "item/twin_b": rgba_png(coal_texels())}
        models = {"item/twin_a": generated("item/twin_a"), "item/twin_b": generated("item/twin_b")}
        both, _ = reader_for(catalog(models, twin), [TWIN_A, TWIN_B])
        self.assertEqual(unidentified_reason(both.identify(*slot_frame(coal_texels()), captured_at=T)), "ambiguous")
        _, templates = reader_for(catalog(), [COAL, TORCH])
        conflict = TemplateIconReader(templates, IconGeometry(2),
                                      learned=LearnedDisagreementTests().learned_reader(TORCH, coal_texels()))
        self.assertEqual(unidentified_reason(conflict.identify(*slot_frame(coal_texels()), captured_at=T)),
                         "conflict")


# ---------------------------------------------------------------------------------------------------
# Pile à reflet d'enchantement animé (lot ID3) : jamais identifiée, mais écartée comme candidate
# ---------------------------------------------------------------------------------------------------

def add_glint(texels, scale, phase=0):
    """Reflet additif simulé : sur chaque texel **opaque**, un motif de pixels (vers le violet) qui varie dans le
    texel, donc non uniforme, et ne rend jamais un pixel plus sombre. Rend ``tweak(pixels, rect)``."""
    def tweak(pixels, rect):
        for ty, tx in zip(*np.nonzero(texels[:, :, 3] == 255), strict=True):
            for py in range(scale):
                for px in range(scale):
                    gx, gy = tx * scale + px, ty * scale + py
                    add = ((gx + 2 * gy + phase) % 4) * 15
                    y, x = rect.y + gy, rect.x + gx
                    pixels[y, x] = np.clip(pixels[y, x].astype(int) + (add, add // 3, add), 0, 255)
    return tweak


def shifted(texels, delta):
    """Même silhouette, couleurs décalées de ``delta`` niveaux."""
    out = texels.copy()
    out[:, :, :3] = np.clip(texels[:, :, :3].astype(int) + delta, 0, 255)
    return out


NEAR, LIGHT = "minecraft:near_shade", "minecraft:light_shade"


class GlintCandidatesTests(unittest.TestCase):
    """Un reflet animé laisse la silhouette intacte et ne peut qu'éclaircir : la pile reste **non identifiée**, mais
    les gabarits de silhouette incompatible sont écartés de ses candidats."""

    def setUp(self):
        models = {"item/near_shade": generated("item/near_shade"), "item/light_shade": generated("item/light_shade")}
        textures = {"item/near_shade": rgba_png(shifted(coal_texels(), 5)),
                    "item/light_shade": rgba_png(shifted(coal_texels(), 80))}
        self.items = [COAL, TORCH, NEAR, LIGHT]
        self.files = catalog(models, textures)
        self.templates = build(self.files, self.items)

    def reader(self, scale=2, **kwargs):
        return TemplateIconReader(self.templates, IconGeometry(scale), **kwargs)

    def glint_frame(self, scale=2, phase=0, **kwargs):
        return slot_frame(coal_texels(), scale, tweak=add_glint(coal_texels(), scale, phase), **kwargs)

    def test_a_glinting_pile_is_never_identified_and_rules_out_a_different_silhouette(self):
        for scale in (2, 3, 4):
            for phase in range(4):
                with self.subTest(scale=scale, phase=phase):
                    reader = self.reader(scale)
                    frame, rect = self.glint_frame(scale, phase)
                    match = reader.explain(frame, rect)
                    self.assertEqual(match.status, MatchStatus.ANIMATED)
                    self.assertIsNone(match.item)
                    field = reader.identify(frame, rect, captured_at=T)
                    self.assertFalse(field.ok)
                    self.assertIsNone(field.value)
                    self.assertEqual(field.quality, Quality.UNREADABLE)
                    self.assertIn(COAL, field.candidates)
                    self.assertNotIn(TORCH, field.candidates)

    def test_the_silhouette_is_the_same_at_every_phase_and_only_a_far_lighter_template_is_ruled_out(self):
        reader = self.reader()
        seen = {reader.identify(*self.glint_frame(phase=phase), captured_at=T).candidates for phase in range(4)}
        self.assertEqual(len(seen), 1)
        candidates = reader.identify(*self.glint_frame(), captured_at=T).candidates
        self.assertIn(NEAR, candidates)  # 5 niveaux de plus que la pile : sous la marge, rien n'est prouvé
        self.assertNotIn(LIGHT, candidates)  # 80 niveaux de plus : un reflet n'éclaircit que

    def test_a_learned_fingerprint_never_identifies_a_glinting_pile(self):
        helper = LearnedDisagreementTests()
        learned = helper.learned_reader(COAL, coal_texels())
        reader = self.reader(learned=learned)
        field = reader.identify(*self.glint_frame(), captured_at=T)
        self.assertFalse(field.ok)
        self.assertIsNone(field.value)
        self.assertNotIn(TORCH, field.candidates)

    def test_a_partly_hidden_silhouette_rules_nothing_out(self):
        def hide_outside(pixels, rect):  # un aplat clair qui déborde de l'icône sur le fond : silhouette fausse
            pixels[rect.y:rect.y + 10, rect.x:rect.x + 14] = (240, 240, 240)

        def hide_inside(pixels, rect):  # un aplat au fond exact sur le bord de l'icône : texels opaques effacés
            pixels[rect.y + 10:rect.y + 20, rect.x + 8:rect.x + 16] = BG

        add = add_glint(coal_texels(), 2)
        for cover in (hide_outside, hide_inside):
            with self.subTest(cover=cover.__name__):
                frame, rect = slot_frame(coal_texels(), 2, tweak=lambda p, r, c=cover: (add(p, r), c(p, r)))
                match = self.reader().explain(frame, rect)
                self.assertEqual(match.status, MatchStatus.UNREADABLE)
                self.assertEqual(match.candidates, ())
                field = self.reader().identify(frame, rect, captured_at=T)
                self.assertIsNone(field.candidates)

    def test_a_hovered_or_unknown_background_rules_nothing_out(self):
        frame, rect = slot_frame(coal_texels(), 2, background=(200, 200, 220),
                                 tweak=add_glint(coal_texels(), 2))
        self.assertIsNone(self.reader().identify(frame, rect, captured_at=T).candidates)

    def test_the_held_reader_has_no_glint_logic(self):
        frame, rect = self.glint_frame()
        self.assertNotEqual(self.reader().held().explain(frame, rect).status, MatchStatus.ANIMATED)

    def test_an_unlit_silhouette_that_no_template_shares_is_not_a_glint(self):
        def widen(pixels, rect):  # un texel opaque en plus, hors du gabarit
            pixels[rect.y:rect.y + 2, rect.x:rect.x + 2] = (250, 250, 250)

        add = add_glint(coal_texels(), 2)
        frame, rect = slot_frame(coal_texels(), 2, tweak=lambda p, r: (add(p, r), widen(p, r)))
        self.assertIsNone(self.reader().identify(frame, rect, captured_at=T).candidates)

REPLAY_ROOT = Path(__file__).resolve().parents[1]
REPLAY_FRAMES = REPLAY_ROOT / "captures" / "qualification-e6" / "id4-survol"
REPLAY_SERIES = {"55546ac7": 4, "336255d3": 3, "95267103": 2}  # préfixes de séries -> échelle de l'interface


def _replay_jar():
    """Jar du client de ``config.local.json`` (``screen.client_jar``, sinon ``screen.font_path``), ou ``None``."""
    config = REPLAY_ROOT / "config.local.json"
    if not config.is_file():
        return None
    try:
        screen = json.loads(config.read_text(encoding="utf-8")).get("screen") or {}
    except ValueError:
        return None
    path = Path(screen.get("client_jar") or screen.get("font_path") or "")
    return path if path.suffix == ".jar" and path.is_file() else None


@unittest.skipUnless(_replay_jar() is not None and all(
    (REPLAY_FRAMES / f"{prefix}-{k}-{kind}_frame.png").is_file()
    for prefix in REPLAY_SERIES for k in range(1, 13) for kind in ("hover", "return")),
    "trames réelles locales, jar du client ou config.local.json absents (ignorés par Git)")


class RealGlintReplayTests(unittest.TestCase):
    """Rejeu passif (simulation, aucune entrée, pas de Minecraft) des trames locales de qualification 10.38 et 10.39
    (1.20.6 vanilla, échelles 4, 3 et 2) : une pomme dorée enchantée, reflet animé, est en case 38 du menu de coffre,
    à des phases différentes du reflet, et un lingot de fer est en case 27."""

    INGOT, APPLE = "minecraft:iron_ingot", "minecraft:golden_apple"

    @classmethod
    def setUpClass(cls):
        import zipfile

        from runtime.client_files import read_png

        from minecraftia.screen_text import font_from_glyph_sheet

        cls._reads = {}
        screen = json.loads((REPLAY_ROOT / "config.local.json").read_text(encoding="utf-8"))["screen"]
        cls.font = font_from_glyph_sheet(read_png(screen["font_path"], screen.get("font_member")))
        with zipfile.ZipFile(_replay_jar()) as jar:
            names = set(jar.namelist())
            cls.templates = build_templates(lambda path: jar.read(path) if path in names else None,
                                            items_from_model_paths(names), decode_png)

    def read(self, prefix, scale, k, kind):
        """Lecture mémorisée par classe : les trois tests de rejeu relisent les mêmes trames (lecture seule)."""
        key = (prefix, scale, k, kind)
        if key not in self._reads:
            self._reads[key] = self._read(*key)
        return self._reads[key]

    def _read(self, prefix, scale, k, kind):
        from runtime.client_files import read_png

        from minecraftia.screen_menus import read_interface
        from minecraftia.screen_observation import Field, Source
        from minecraftia.screen_profile import ClientProfile

        sheet = read_png(REPLAY_FRAMES / f"{prefix}-{k}-{kind}_frame.png")
        frame = Frame(sheet.width, sheet.height, bytes(sheet.data))
        profile = ClientProfile(
            resolution=(sheet.width, sheet.height), version=Field.valid("1.20.6", Source.CONFIG, 0.9, None, "rejeu"),
            gui_scale=Field.valid(scale, Source.DERIVED, 1.0, None, "rejeu"),
            key_codes=Field.valid((("key.forward", 0x11),), Source.CONFIG, 0.9, None, "rejeu"),
            reduced_debug_info=Field.valid(False, Source.CONFIG, 0.9, None, "rejeu"))
        reader = TemplateIconReader(self.templates, IconGeometry(scale))
        return frame, read_interface(frame, profile, captured_at=1.0, cursor=CursorState(True, (10, 10)),
                                     font=self.font, icons=reader)

    def test_the_ingot_is_ruled_out_for_the_apple_at_every_scale_and_phase_and_it_is_never_identified(self):
        for prefix, scale in REPLAY_SERIES.items():
            readable = 0
            for k in range(1, 13):
                for kind in ("hover", "return"):
                    with self.subTest(scale=scale, series=k, frame=kind):
                        _, reading = self.read(prefix, scale, k, kind)
                        item = reading.menu.slots[38].item
                        self.assertFalse(item.ok)
                        self.assertIsNone(item.value)
                        if not reading.layout.verified[38]:  # infobulle sur la case : rien n'est lu, rien n'est exclu
                            self.assertIsNone(item.candidates)
                            continue
                        readable += 1
                        self.assertIsNotNone(item.candidates)
                        self.assertNotIn(self.INGOT, item.candidates)
                        self.assertIn(self.APPLE, item.candidates)
            self.assertGreaterEqual(readable, 20, scale)  # des phases différentes du reflet à chaque échelle

    def test_the_animated_pile_compares_equal_by_silhouette_across_phases_although_its_thumbnail_changes(self):
        from minecraftia.screen_actions import is_animated_content, slot_contents

        for prefix, scale in REPLAY_SERIES.items():
            contents, thumbnails = set(), set()
            for k in range(1, 13):
                for kind in ("hover", "return"):
                    _, reading = self.read(prefix, scale, k, kind)
                    if not reading.layout.verified[38]:
                        continue
                    content = slot_contents(reading.menu, reading.thumbnails)[38]
                    self.assertTrue(is_animated_content(content), (scale, k, kind))
                    contents.add(content)
                    thumbnails.add(reading.thumbnails[38])
            with self.subTest(scale=scale):
                self.assertEqual(len(contents), 1)  # même quantité, même silhouette, à toutes les phases
                self.assertGreater(len(thumbnails), 10)  # alors que la vignette change presque à chaque lecture

    def test_the_engine_no_longer_counts_the_apple_among_the_piles_that_could_be_the_ingot(self):
        from minecraftia.engine import anonymous_blockers
        from minecraftia.screen_observation import _split_slots

        for prefix, scale in REPLAY_SERIES.items():
            for k in range(1, 13):
                with self.subTest(scale=scale, series=k):
                    frame, reading = self.read(prefix, scale, k, "return")
                    chest, player, _, marker = _split_slots(reading.menu.slots, frame.width, frame.height,
                                                            reading.thumbnails)
                    state = type("State", (), {})()
                    state.unidentified, state.chest_slots, state.player_slots = marker, chest, player
                    self.assertTrue(marker.player_confirmed)  # le lingot identifié confirme son gabarit
                    blockers = anonymous_blockers(state, self.INGOT, ("player", 0))
                    self.assertNotIn(11, [position for group, position, _ in blockers if group == "player"])
                    # la pomme reste une pile qui pourrait être une pomme dorée : jamais identifiée ni exclue à tort
                    self.assertEqual(len(anonymous_blockers(state, self.APPLE, ("player", 0))), len(blockers) + 1)


POTION_FRAME = REPLAY_FRAMES / "4ac0da6b-1-return_frame.png"


@unittest.skipUnless(_replay_jar() is not None and POTION_FRAME.is_file(),
                     "trame réelle locale, jar du client ou config.local.json absents (ignorés par Git)")


class RealPotionReplayTests(unittest.TestCase):
    """Rejeu passif (simulation, aucune entrée) de la trame locale de qualification 10.44 (1.20.6 vanilla, échelle 4,
    curseur garé) : cases 27 à 30 d'un menu de coffre = pomme dorée x4, flèche de rapidité x4, potion de rapidité x1,
    lingot de fer x16. La potion était lue ``glass_bottle`` : sa couche de liquide teintée tombait dans la zone de
    quantité neutralisée."""

    @classmethod
    def setUpClass(cls):
        RealGlintReplayTests.setUpClass.__func__(cls)

    read, _read = RealGlintReplayTests.read, RealGlintReplayTests._read

    def test_the_speed_potion_is_never_the_glass_bottle_and_the_ingot_is_still_identified(self):
        _, reading = self.read("4ac0da6b", 4, 1, "return")
        potion = reading.menu.slots[29].item
        self.assertEqual((potion.ok, potion.value), (True, "minecraft:potion"))
        self.assertNotIn("minecraft:glass_bottle", potion.candidates or ())
        ingot = reading.menu.slots[30].item
        self.assertTrue(ingot.ok)
        self.assertEqual(ingot.value, "minecraft:iron_ingot")
        self.assertIsNone(reading.menu.slots[28].item.value)  # la flèche à pointe teintée n'est pas non plus un gabarit


class ConstructionTests(unittest.TestCase):
    def test_invalid_arguments(self):
        templates = TemplateSet((), np.zeros((0, 16, 16, 4)), {})
        with self.assertRaises(Uncertain):
            TemplateIconReader(object(), IconGeometry(2))
        with self.assertRaises(Uncertain):
            TemplateIconReader(templates, IconGeometry(2, icon_cells=8))
        with self.assertRaises(Uncertain):
            TemplateIconReader(templates, IconGeometry(2), tolerance=-1)
        with self.assertRaises(Uncertain):
            TemplateIconReader(templates, IconGeometry(2), background=(1, 2))
        with self.assertRaises(Uncertain):
            TemplateSet((COAL, COAL), np.zeros((2, 16, 16, 4)), {})

    def test_empty_template_set_identifies_nothing(self):
        reader = TemplateIconReader(build({}, []), IconGeometry(2))
        self.assertEqual(explain(reader, coal_texels()).status, MatchStatus.UNKNOWN)
        self.assertEqual(dict(reader.indistinguishable()), {})



# ---------------------------------------------------------------------------------------------------
# Silhouettes des cases vides d'armure et de seconde main (E8.2, 10.69)
# ---------------------------------------------------------------------------------------------------

def silhouette_files(**changes):
    """Ressources FICTIVES : les cinq textures de silhouette (alpha 0 ou 255, gris 85) à leurs chemins du client."""
    files = {path: rgba_png(fx.fictive_silhouettes()[(role, rank)]) for role, rank, path in SILHOUETTE_TEXTURES}
    files.update(changes)
    return files


class SilhouetteTests(unittest.TestCase):
    def test_the_five_textures_are_read_from_the_resources(self):
        found = build_silhouettes(silhouette_files(), decode_png)
        self.assertEqual(found.keys(), (("armor", 0), ("armor", 1), ("armor", 2), ("armor", 3), ("offhand", 0)))

    def test_a_missing_invalid_blank_or_animated_texture_is_ignored_never_guessed(self):
        helmet = "assets/minecraft/textures/item/empty_armor_slot_helmet.png"
        chest = "assets/minecraft/textures/item/empty_armor_slot_chestplate.png"
        files = silhouette_files()
        del files[helmet]
        files[chest] = rgba_png(blank())
        files["assets/minecraft/textures/item/empty_armor_slot_boots.png"] = b"pas un png"
        files["assets/minecraft/textures/item/empty_armor_slot_boots.png.mcmeta"] = b"{}"
        files["assets/minecraft/textures/item/empty_armor_slot_leggings.png.mcmeta"] = b'{"animation": {}}'
        found = build_silhouettes(files, decode_png)
        self.assertEqual(found.keys(), (("offhand", 0),))
        self.assertEqual(len(build_silhouettes({}, decode_png)), 0)

    def frame_of(self, key, scale=2, tweak=None):
        return slot_frame(fx.fictive_silhouettes()[key], scale, tweak=tweak)

    def test_the_exact_silhouette_matches_only_its_own_key(self):
        found = build_silhouettes(silhouette_files(), decode_png)
        frame, rect = self.frame_of(("armor", 0))
        geometry = IconGeometry(2)
        self.assertTrue(matches_silhouette(found, ("armor", 0), frame, rect, geometry))
        for other in (("armor", 1), ("armor", 3), ("offhand", 0), ("main", 0), None):
            with self.subTest(other=other):
                self.assertFalse(matches_silhouette(found, other, frame, rect, geometry))

    def test_one_foreign_pixel_or_a_non_uniform_texel_is_not_the_silhouette(self):
        found, geometry = build_silhouettes(silhouette_files(), decode_png), IconGeometry(2)

        def one_pixel(pixels, rect):
            pixels[rect.y + 6, rect.x + 6] = (200, 0, 0)

        def one_texel(pixels, rect):
            pixels[rect.y + 8:rect.y + 10, rect.x + 8:rect.x + 10] = (200, 0, 0)

        base, rect = self.frame_of(("armor", 0))
        self.assertTrue(matches_silhouette(found, ("armor", 0), base, rect, geometry))
        for name, tweak in (("un pixel", one_pixel), ("un texel", one_texel)):
            frame, _ = self.frame_of(("armor", 0), tweak=tweak)
            with self.subTest(name=name):
                self.assertFalse(matches_silhouette(found, ("armor", 0), frame, rect, geometry))
        self.assertFalse(matches_silhouette(None, ("armor", 0), base, rect, geometry))


class TestHostileModels(unittest.TestCase):
    def test_a_deeply_nested_model_is_invalid_not_a_crash(self):
        deep = b"[" * 200_000 + b"]" * 200_000
        model = resolve_item_model({"assets/minecraft/models/item/deep.json": deep}.get, "minecraft:deep")
        self.assertEqual(model.status, ModelStatus.INVALID)


if __name__ == "__main__":
    unittest.main()
