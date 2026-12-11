import json
import tempfile
import unittest
from pathlib import Path

from runtime.minecraft_control import ControlError, Windows

from minecraftia.state import Config, Uncertain
from minecraftia.window_selection import (
    WindowConfigError,
    WindowCriteria,
    WindowSelectionError,
    load_window_criteria,
    parse_window_criteria,
    select_window,
)

ROOT = Path(__file__).resolve().parents[1]


def window(hwnd, title, cls="GLFW30", exe=r"C:\Java\bin\javaw.exe", pid=None):
    return {"hwnd": hwnd, "pid": pid or hwnd * 10, "title": title, "class_name": cls, "executable": exe}


class FakeDesktop:
    choose = Windows.choose

    def __init__(self, items):
        self.items = items

    def candidates(self):
        return self.items


class SelectionTests(unittest.TestCase):
    def test_any_title_is_recognised_by_process_and_class(self):
        items = [window(1, "Mon modpack perso 1.21 - Solo"), window(2, "Minecraft Launcher", cls="Chrome_WidgetWin_1",
                                                                     exe=r"C:\MC\launcher.exe"),
                 window(3, "Notes", cls="Notepad", exe=r"C:\Windows\notepad.exe")]
        self.assertEqual(select_window(items)["hwnd"], 1)

    def test_process_name_is_case_insensitive_and_java_exe_accepted(self):
        self.assertEqual(select_window([window(4, "x", exe=r"C:\JDK\BIN\JAVA.EXE")])["hwnd"], 4)

    def test_several_candidates_list_them_and_never_choose(self):
        items = [window(1, "Client A"), window(2, "Client B")]
        with self.assertRaises(WindowSelectionError) as ctx:
            select_window(items)
        message = str(ctx.exception)
        for expected in ("hwnd=1", "hwnd=2", "pid=10", "javaw.exe", "GLFW30", "Client A", "--hwnd", "window"):
            self.assertIn(expected, message)

    def test_no_candidate_lists_other_windows_and_how_to_choose(self):
        items = [window(7, "Chrome", cls="Chrome_WidgetWin_1", exe=r"C:\chrome.exe"),
                 window(8, "Opaque", exe="")]
        with self.assertRaises(WindowSelectionError) as ctx:
            select_window(items)
        message = str(ctx.exception)
        self.assertIn("Aucune fenêtre", message)
        self.assertNotIn("hwnd=7", message)
        self.assertIn("1 autres fenêtres", message)
        self.assertIn("inaccessible", message)
        self.assertIn("--hwnd", message)
        with self.assertRaises(WindowSelectionError):
            select_window([])

    def test_unreadable_executable_is_never_selected_automatically(self):
        with self.assertRaises(WindowSelectionError):
            select_window([window(8, "FTB Presents", exe="")])

    def test_explicit_hwnd_wins_over_ambiguity_and_criteria(self):
        items = [window(1, "A"), window(2, "B"), window(3, "Other", cls="Foo", exe="")]
        self.assertEqual(select_window(items, hwnd=2)["hwnd"], 2)
        self.assertEqual(select_window(items, WindowCriteria(title_pattern="zzz"), hwnd=3)["hwnd"], 3)

    def test_explicit_hwnd_must_be_a_visible_window(self):
        with self.assertRaises(WindowSelectionError) as ctx:
            select_window([window(1, "A")], hwnd=99)
        self.assertIn("99", str(ctx.exception))

    def test_configured_criteria_replace_defaults(self):
        items = [window(1, "Client A"), window(2, "Client B"),
                 window(3, "Autre", cls="SDL_app", exe=r"C:\Prism\runtime\java-custom.exe")]
        criteria = parse_window_criteria({"processes": ["java-custom.exe"], "classes": ["SDL_app"]})
        self.assertTrue(criteria.configured)
        self.assertEqual(select_window(items, criteria)["hwnd"], 3)

    def test_title_pattern_disambiguates_as_complement(self):
        items = [window(1, "Client A"), window(2, "Client B")]
        criteria = parse_window_criteria({"title_pattern": "B$"})
        self.assertEqual(select_window(items, criteria)["hwnd"], 2)

    def test_default_criteria_without_window_key(self):
        criteria = parse_window_criteria(None)
        self.assertEqual((criteria.processes, criteria.classes, criteria.title_pattern, criteria.configured),
                         (("javaw.exe", "java.exe"), ("GLFW30",), None, False))

    def test_invalid_window_keys_are_rejected(self):
        for bad in ([], {"processes": []}, {"processes": [1]}, {"classes": "GLFW30"},
                    {"title_pattern": "("}, {"title_pattern": ""}, {"inconnu": 1}):
            with self.assertRaises(WindowConfigError, msg=bad):
                parse_window_criteria(bad)

    def test_windows_choose_uses_selection_and_raises_control_error(self):
        desktop = FakeDesktop([window(1, "A"), window(2, "B")])
        with self.assertRaises(ControlError):
            desktop.choose()
        self.assertEqual(desktop.choose(2)["hwnd"], 2)
        self.assertEqual(desktop.choose(None, parse_window_criteria({"title_pattern": "A"}))["hwnd"], 1)


class ConfigTests(unittest.TestCase):
    def write(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def example(self):
        return json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))

    def test_existing_example_config_still_loads_with_defaults(self):
        config = Config.load(ROOT / "config.example.json")
        self.assertFalse(config.window.configured)
        self.assertEqual(config.window.classes, ("GLFW30",))
        self.assertFalse(load_window_criteria(ROOT / "config.example.json").configured)
        self.assertFalse(load_window_criteria(None).configured)

    def test_config_with_window_key(self):
        data = self.example() | {"window": {"processes": ["javaw.exe"], "title_pattern": "^Mon"}}
        config = Config.load(self.write(data))
        self.assertTrue(config.window.configured)
        self.assertEqual(config.window.title_pattern, "^Mon")
        self.assertEqual(load_window_criteria(self.write(data)).processes, ("javaw.exe",))

    def test_invalid_window_key_makes_config_invalid(self):
        with self.assertRaises(Uncertain):
            Config.load(self.write(self.example() | {"window": {"classes": []}}))


if __name__ == "__main__":
    unittest.main()
