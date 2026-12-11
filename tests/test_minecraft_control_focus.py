"""``Windows.focus`` avec une API Win32 simulée : refus puis attachement de thread, détachement garanti."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime.minecraft_control import ControlError, Windows

HWND, OTHER = 500, 900
TARGET = {"hwnd": HWND, "minimized": False}


class FakeUser32:
    def __init__(self, direct=True, after_attach=True, attach_ok=True, raises=False):
        self.foreground, self.calls = OTHER, []
        self.direct, self.after_attach, self.attach_ok, self.raises = direct, after_attach, attach_ok, raises
        self.attached = False

    def GetForegroundWindow(self):
        return self.foreground

    def GetWindowThreadProcessId(self, hwnd, _):
        return {HWND: 11, OTHER: 22}.get(hwnd, 0)

    def AttachThreadInput(self, current, owner, attach):
        self.calls.append(("attach", current, owner, attach))
        if attach and not self.attach_ok:
            return 0
        self.attached = attach
        return 1

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("set", self.attached))
        if self.raises and self.attached:
            raise OSError("boom")
        granted = self.after_attach if self.attached else self.direct
        if granted:
            self.foreground = hwnd
        return 1 if granted else 0


class FakeKernel32:
    def GetCurrentThreadId(self):
        return 33


def windows(user32):
    adapter = Windows.__new__(Windows)
    adapter.u, adapter.k = user32, FakeKernel32()
    return adapter


@mock.patch("runtime.minecraft_control.time.sleep", lambda _: None)
class FocusTests(unittest.TestCase):
    def test_direct_success_does_not_attach(self):
        user = FakeUser32()
        windows(user).focus(TARGET)
        self.assertEqual(user.calls, [("set", False)])

    def test_success_after_attaching_threads_then_detaches(self):
        user = FakeUser32(direct=False)
        windows(user).focus(TARGET)
        self.assertEqual(user.calls, [("set", False), ("attach", 33, 22, True), ("set", True),
                                      ("attach", 33, 22, False)])
        self.assertFalse(user.attached)

    def test_failure_after_attaching_raises_and_still_detaches(self):
        user = FakeUser32(direct=False, after_attach=False)
        with mock.patch("runtime.minecraft_control.time.monotonic", side_effect=[0.0, 0.1, 1.0]):
            with self.assertRaises(ControlError):
                windows(user).focus(TARGET)
        self.assertFalse(user.attached)
        self.assertEqual(user.calls[-1], ("attach", 33, 22, False))

    def test_detach_is_guaranteed_when_the_retry_raises(self):
        user = FakeUser32(direct=False, raises=True)
        with self.assertRaises(OSError):
            windows(user).focus(TARGET)
        self.assertFalse(user.attached)

    def test_attach_refused_means_no_detach_call(self):
        user = FakeUser32(direct=False, after_attach=False, attach_ok=False)
        with mock.patch("runtime.minecraft_control.time.monotonic", side_effect=[0.0, 0.1, 1.0]):
            with self.assertRaises(ControlError):
                windows(user).focus(TARGET)
        self.assertNotIn(("attach", 33, 22, False), user.calls)

    def test_minimized_window_is_refused_without_any_call(self):
        user = FakeUser32()
        with self.assertRaises(ControlError):
            windows(user).focus({"hwnd": HWND, "minimized": True})
        self.assertEqual(user.calls, [])


if __name__ == "__main__":
    unittest.main()
