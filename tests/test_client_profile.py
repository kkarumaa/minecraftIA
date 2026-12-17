import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime import client_files

from minecraftia.screen_observation import Quality
from minecraftia.screen_profile import (
    EXTENDED_FLAG,
    MOUSE_CODE_BASE,
    REQUIRED_ACTIONS,
    ProfileReason,
    build_client_profile,
    confirm_gui_scale,
    effective_gui_scale,
    is_mouse_code,
    parse_options,
    physical_key_code,
    resolve_key_codes,
    split_key_code,
)

DATA = Path(__file__).resolve().parent / "data"


def text(name):
    return (DATA / name).read_bytes().decode("utf-8")


def profile(name, resolution=(1280, 720), **kwargs):
    return build_client_profile(parse_options(text(name)), resolution, **kwargs)


class FakeLayout:
    """Disposition simulée : ``vk_for`` associe un code clavier à une touche virtuelle (0 = aucune)."""

    def __init__(self, vk_for=None):
        self.vk_for = vk_for or {}

    def scan_to_vk(self, code):
        return self.vk_for.get(code, 0x41)


class ParserTests(unittest.TestCase):
    def test_default_file(self):
        reading = parse_options(text("options_default_qwerty.txt"))
        self.assertTrue(reading.found)
        self.assertFalse(reading.truncated)
        self.assertEqual(reading.problems, ())
        self.assertEqual(reading.duplicates, ())
        self.assertEqual(reading.get("guiScale"), "2")
        self.assertEqual(reading.get("key_key.forward"), "key.keyboard.w")
        self.assertEqual(reading.get("lang"), "fr_fr")
        self.assertIsNone(reading.get("absent"))

    def test_value_may_contain_colon(self):
        reading = parse_options("resourcePacks:[\"a:b\"]\n")
        self.assertEqual(reading.get("resourcePacks"), '["a:b"]')

    def test_bom_and_crlf(self):
        reading = parse_options(text("options_bom_crlf.txt"))
        self.assertEqual(reading.get("guiScale"), "2")
        self.assertEqual(reading.get("key_key.jump"), "key.keyboard.space")
        self.assertFalse(reading.truncated)
        self.assertTrue(build_client_profile(reading, (1280, 720)).key_codes.ok)

    def test_truncated_file_drops_partial_last_line(self):
        reading = parse_options(text("options_truncated.txt"))
        self.assertTrue(reading.truncated)
        self.assertIsNone(reading.get("key_key.jump"))
        self.assertEqual(len(reading.problems), 1)

    def test_empty_and_missing(self):
        self.assertTrue(parse_options("").truncated)
        self.assertFalse(parse_options(None).found)

    def test_line_without_separator_is_a_problem(self):
        reading = parse_options("guiScale:2\nn'importe quoi\nlang:fr_fr\n")
        self.assertEqual(len(reading.problems), 1)
        self.assertEqual(reading.get("lang"), "fr_fr")

    def test_duplicates_are_reported_and_last_wins(self):
        reading = parse_options(text("options_duplicates.txt"))
        self.assertEqual(set(reading.duplicates), {"guiScale", "key_key.jump"})
        self.assertEqual(reading.get("guiScale"), "3")


class KeyTableTests(unittest.TestCase):
    def test_physical_codes_match_existing_input_table(self):
        from runtime.minecraft_control import KEYS
        for mc, name in (("w", "w"), ("a", "a"), ("s", "s"), ("d", "d"), ("e", "e"), ("q", "q"), ("f", "f"),
                         ("t", "t"), ("space", "space"), ("left.shift", "shift"), ("left.control", "ctrl"),
                         ("escape", "esc"), ("enter", "enter"), ("tab", "tab"), ("f3", "f3"), ("f5", "f5"),
                         ("up", "up"), ("down", "down"), ("left", "left"), ("right", "right"),
                         *((str(n), str(n)) for n in range(1, 10))):
            scan, _, extended = KEYS[name]
            self.assertEqual(physical_key_code(f"key.keyboard.{mc}"), scan | (EXTENDED_FLAG if extended else 0), mc)

    def test_extended_split(self):
        self.assertEqual(split_key_code(physical_key_code("key.keyboard.up")), (0x48, True))
        self.assertEqual(split_key_code(physical_key_code("key.keyboard.w")), (0x11, False))
        with self.assertRaises(ValueError):
            split_key_code(physical_key_code("key.mouse.left"))

    def test_mouse_buttons(self):
        self.assertEqual(physical_key_code("key.mouse.left"), MOUSE_CODE_BASE)
        self.assertEqual(physical_key_code("key.mouse.right"), MOUSE_CODE_BASE + 1)
        self.assertEqual(physical_key_code("key.mouse.middle"), MOUSE_CODE_BASE + 2)
        self.assertEqual(physical_key_code("key.mouse.4"), MOUSE_CODE_BASE + 3)
        self.assertTrue(is_mouse_code(physical_key_code("key.mouse.5")))
        self.assertFalse(is_mouse_code(physical_key_code("key.keyboard.w")))

    def test_unknown_names_are_none(self):
        for name in ("key.keyboard.unknown", "key.keyboard.world.1", "key.keyboard.", "key.mouse.99", "w", "", None, 3):
            self.assertIsNone(physical_key_code(name), name)

    def test_codes_are_unique_per_name(self):
        from minecraftia.screen_profile import _KEYBOARD
        codes = [physical_key_code(f"key.keyboard.{n}") for n in _KEYBOARD]
        self.assertEqual(len(codes), len(set(codes)))


class ProfileTests(unittest.TestCase):
    def test_default_qwerty_profile(self):
        p = profile("options_default_qwerty.txt")
        self.assertTrue(p.key_codes.ok)
        keys = dict(p.key_codes.value)
        self.assertEqual(keys["key.forward"], 0x11)
        self.assertEqual(keys["key.attack"], MOUSE_CODE_BASE)
        self.assertIn("key.hotbar.9", keys)
        self.assertTrue(set(REQUIRED_ACTIONS) <= set(keys))
        self.assertEqual(p.language.value, "fr_fr")
        self.assertEqual(p.resource_packs.value, ("vanilla",))
        self.assertIs(p.raw_mouse_input.value, True)
        self.assertIs(p.pause_on_lost_focus.value, True)
        self.assertIs(p.reduced_debug_info.value, False)
        self.assertIs(p.invert_y.value, False)
        self.assertEqual(p.fov.value, 70.0)
        self.assertEqual(p.mouse_sensitivity.value, 0.5)
        self.assertEqual(p.gui_scale_option.value, 2)
        self.assertEqual(p.gui_scale.value, 2)
        self.assertEqual(p.reasons, (ProfileReason.UNKNOWN_FORMAT,))  # version non fournie : jamais devinée
        self.assertEqual(profile("options_default_qwerty.txt", version="1.20.6", loader="vanilla").reasons, ())

    def test_azerty_remapped_keys_do_not_depend_on_layout(self):
        # Sur AZERTY la touche w de GLFW porte l'étiquette Z : le scancode reste celui de la position physique.
        azerty = FakeLayout({0x11: 0x5A})
        reading = parse_options(text("options_azerty_remapped.txt"))
        resolver = client_files.layout_checked_resolver(azerty)
        keys = dict(build_client_profile(reading, (1280, 720), key_resolver=resolver).key_codes.value)
        self.assertEqual(keys["key.forward"], physical_key_code("key.keyboard.up"))
        self.assertEqual(keys["key.inventory"], 0x17)
        self.assertEqual(keys["key.sneak"], 0x36)
        self.assertEqual(keys["key.drop"], 0x22)
        self.assertEqual(keys["key.left"], 0x1E)
        qwerty = dict(profile("options_azerty_remapped.txt").key_codes.value)
        self.assertEqual(keys, qwerty)

    def test_layout_without_the_key_makes_keys_unknown(self):
        p = build_client_profile(parse_options(text("options_default_qwerty.txt")), (1280, 720),
                                 key_resolver=client_files.layout_checked_resolver(FakeLayout({0x11: 0})))
        self.assertFalse(p.key_codes.ok)
        self.assertIn(ProfileReason.UNKNOWN_KEYS, p.reasons)
        self.assertIn("key.forward", p.key_codes.evidence)

    def test_mouse_buttons_file(self):
        keys = dict(profile("options_mouse_buttons.txt").key_codes.value)
        self.assertEqual(keys["key.pickItem"], MOUSE_CODE_BASE + 2)
        self.assertEqual(keys["key.drop"], MOUSE_CODE_BASE + 3)

    def test_truncated_gives_unknown_keys(self):
        p = profile("options_truncated.txt")
        self.assertFalse(p.key_codes.ok)
        self.assertIsNone(p.key_codes.value)
        self.assertEqual(p.key_codes.quality, Quality.UNREADABLE)
        self.assertIn(ProfileReason.UNKNOWN_KEYS, p.reasons)

    def test_conflicting_duplicates_are_ambiguous(self):
        p = profile("options_duplicates.txt")
        self.assertEqual(p.key_codes.quality, Quality.INCONSISTENT)
        self.assertIn("key.jump", p.key_codes.evidence)

    def test_identical_duplicates_are_not_ambiguous(self):
        reading = parse_options(text("options_default_qwerty.txt") + "key_key.jump:key.keyboard.space\n")
        self.assertTrue(resolve_key_codes(reading).ok)

    def test_missing_file_gives_unknown_keys_without_default_fallback(self):
        p = build_client_profile(parse_options(None), (1280, 720))
        self.assertEqual(p.key_codes.quality, Quality.MASKED)
        self.assertIn(ProfileReason.UNKNOWN_KEYS, p.reasons)
        self.assertFalse(p.gui_scale.ok)

    def test_required_action_absent_or_unrecognized(self):
        base = text("options_default_qwerty.txt")
        absent = parse_options(base.replace("key_key.jump:key.keyboard.space\n", ""))
        self.assertFalse(resolve_key_codes(absent).ok)
        weird = parse_options(base.replace("key.keyboard.space", "key.keyboard.inconnue"))
        self.assertFalse(resolve_key_codes(weird).ok)
        unbound = parse_options(base.replace("key.keyboard.space", "key.keyboard.unknown"))
        self.assertFalse(resolve_key_codes(unbound).ok)

    def test_unknown_optional_key_is_just_omitted(self):
        base = text("options_default_qwerty.txt").replace("chat:key.keyboard.t", "chat:key.keyboard.zzz")
        keys = dict(resolve_key_codes(parse_options(base)).value)
        self.assertNotIn("key.chat", keys)

    def test_unrecognized_values_become_unknown(self):
        base = text("options_default_qwerty.txt")
        broken = (base.replace("rawMouseInput:true", "rawMouseInput:peut-etre").replace("lang:fr_fr", "lang:???")
                  .replace("resourcePacks:[\"vanilla\"]", "resourcePacks:{oops").replace("fov:0.0", "fov:nan")
                  .replace("mouseSensitivity:0.5", "mouseSensitivity:7").replace("guiScale:2", "guiScale:deux"))
        p = build_client_profile(parse_options(broken), (1280, 720))
        for name in ("raw_mouse_input", "language", "resource_packs", "fov", "mouse_sensitivity", "gui_scale_option"):
            field = getattr(p, name)
            self.assertFalse(field.ok, name)
            self.assertIsNone(field.value, name)
        self.assertFalse(p.gui_scale.ok)
        self.assertIn(ProfileReason.UNREADABLE_SCALE, p.reasons)

    def test_absent_options_are_masked_not_defaulted(self):
        p = build_client_profile(parse_options("lang:fr_fr\n"), (1280, 720))
        self.assertEqual(p.pause_on_lost_focus.quality, Quality.MASKED)
        self.assertEqual(p.raw_mouse_input.quality, Quality.MASKED)

    def test_fingerprint_changes_with_scale(self):
        a = profile("options_default_qwerty.txt", version="1.20.6")
        b = profile("options_gui4.txt", version="1.20.6")
        self.assertNotEqual(a.fingerprint, b.fingerprint)


class GuiScaleTests(unittest.TestCase):
    def test_effective_scale_automatic_explicit_and_unicode(self):
        cases = {
            "auto: la plus grande échelle qui tient": [((0, 1280, 720, False), 3), ((0, 1920, 1080, False), 4),
                                                       ((0, 640, 480, False), 2), ((0, 320, 240, False), 1),
                                                       ((0, 100, 100, False), 1)],
            "explicite plafonnée par la fenêtre": [((2, 1920, 1080, False), 2), ((4, 1920, 1080, False), 4),
                                                   ((4, 1280, 720, False), 3), ((4, 640, 480, False), 2)],
            "unicode forcé: impair arrondi au pair": [((0, 1280, 720, True), 4), ((2, 1280, 720, True), 2)],
        }
        for name, table in cases.items():
            for args, expected in table:
                with self.subTest(name, args=args):
                    self.assertEqual(effective_gui_scale(*args), expected)

    def test_invalid_inputs(self):
        for args in ((-1, 1280, 720, False), (True, 1280, 720, False), (2, 0, 720, False), (2, 1280, 720, None),
                     ("2", 1280, 720, False)):
            self.assertIsNone(effective_gui_scale(*args), args)

    def test_profiles_from_fixtures(self):
        self.assertEqual(profile("options_gui0.txt", (1920, 1080)).gui_scale.value, 4)
        self.assertEqual(profile("options_gui0.txt", (1280, 720)).gui_scale.value, 3)
        self.assertEqual(profile("options_default_qwerty.txt", (1920, 1080)).gui_scale.value, 2)
        self.assertEqual(profile("options_gui4.txt", (1920, 1080)).gui_scale.value, 4)
        self.assertEqual(profile("options_gui4.txt", (1280, 720)).gui_scale.value, 3)

    def test_confirm_with_measure(self):
        p = profile("options_gui4.txt", (1920, 1080), version="1.20.6")
        self.assertEqual(p.gui_scale.confidence, 0.8)
        agree = confirm_gui_scale(p, 4)
        self.assertEqual((agree.gui_scale.value, agree.gui_scale.confidence), (4, 1.0))
        for measured in (3, None):
            bad = confirm_gui_scale(p, measured)
            self.assertFalse(bad.gui_scale.ok)
            self.assertEqual(bad.reasons, (ProfileReason.UNREADABLE_SCALE,))


class FileTests(unittest.TestCase):
    def make_instance(self, sub="", content=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / sub
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "options.txt"
        path.write_bytes(content if content is not None else (DATA / "options_default_qwerty.txt").read_bytes())
        return Path(tmp.name), path

    def test_locates_in_dir_and_known_subdirs(self):
        for sub in ("", ".minecraft", "minecraft"):
            root, path = self.make_instance(sub)
            self.assertEqual(client_files.locate_options(root), path)

    def test_missing_dir_or_file(self):
        self.assertIsNone(client_files.locate_options(None))
        self.assertIsNone(client_files.locate_options(""))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(client_files.locate_options(tmp))
            reading = client_files.read_options(tmp)
            self.assertFalse(reading.found)
            p = client_files.load_client_profile(tmp, (1280, 720))
            self.assertIn(ProfileReason.UNKNOWN_KEYS, p.reasons)
        self.assertFalse(client_files.read_options(Path(tmp) / "inexistant").found)

    def test_read_is_read_only(self):
        root, path = self.make_instance()
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        os.chmod(path, 0o444)
        self.addCleanup(os.chmod, path, 0o666)
        client_files.load_client_profile(root, (1280, 720), version="1.20.6")
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_invalid_utf8_is_unreadable(self):
        root, _ = self.make_instance(content=b"guiScale:2\n\xff\xfe\n")
        reading = client_files.read_options(root)
        self.assertFalse(reading.found)
        self.assertTrue(reading.problems)
        self.assertFalse(client_files.load_client_profile(root, (1280, 720)).key_codes.ok)

    def test_oversized_file_is_refused(self):
        root, _ = self.make_instance(content=b"a:b\n" * (client_files.MAX_OPTIONS_BYTES // 4 + 10))
        self.assertFalse(client_files.read_options(root).found)

    def test_bom_file_from_disk(self):
        root, _ = self.make_instance(content=(DATA / "options_bom_crlf.txt").read_bytes())
        self.assertTrue(client_files.load_client_profile(root, (1280, 720)).key_codes.ok)

    def test_load_profile_with_injected_layout(self):
        root, _ = self.make_instance()
        p = client_files.load_client_profile(root, (1280, 720), layout=FakeLayout(), version="1.20.6", loader="vanilla")
        self.assertEqual(p.reasons, ())

    @unittest.skipUnless(os.name == "nt", "Windows requis")
    def test_real_windows_layout_smoke(self):
        layout = client_files.WindowsKeyboardLayout()
        self.assertRegex(layout.layout_id, r"^[0-9a-f]{4}$")
        code = physical_key_code("key.keyboard.w")
        self.assertNotEqual(layout.scan_to_vk(code), 0)
        self.assertIsNotNone(layout.label(code))


if __name__ == "__main__":
    unittest.main()
