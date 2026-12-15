# Copyright 2026 Wuyang Zhou and Tianyu Wei
# SPDX-License-Identifier: Apache-2.0

"""Bounded Windows input adapter for a foreground Minecraft game. Python 3.8+."""
import ctypes as C
import math
import multiprocessing as MP
import os
import sys
import time
from ctypes import wintypes as W
from pathlib import Path

if __name__ == '__main__':
    sys.exit('Use scripts/mc.py. Raw input actions are disabled.')

from runtime.win_capture import ScreenCapture

from minecraftia.precise_wait import PreciseWait
from minecraftia.screen_profile import MOUSE_CODE_BASE, split_key_code
from minecraftia.window_selection import WindowCriteria, WindowSelectionError, classify, select_window

ROOT = Path(__file__).resolve().parent
STOP_FILE = ROOT / '.minecraft-control-stop'
MAX_SECONDS = 5.0
POINTER_SETTLE = 0.05  # s, stabilisation du pointeur de menu après SetCursorPos (défaut de toutes les actions)
# Physical PC scan codes; extended keys are marked separately.
KEYS = {
    'w': (0x11, 0x57, False), 'a': (0x1e, 0x41, False),
    's': (0x1f, 0x53, False), 'd': (0x20, 0x44, False),
    'e': (0x12, 0x45, False), 'q': (0x10, 0x51, False),
    'f': (0x21, 0x46, False), 't': (0x14, 0x54, False),
    'h': (0x23, 0x48, False),
    'space': (0x39, 0x20, False), 'shift': (0x2a, 0xa0, False),
    'ctrl': (0x1d, 0xa2, False), 'esc': (0x01, 0x1b, False),
    'enter': (0x1c, 0x0d, False), 'tab': (0x0f, 0x09, False),
    'f3': (0x3d, 0x72, False), 'f5': (0x3f, 0x74, False),
    'up': (0x48, 0x26, True), 'down': (0x50, 0x28, True),
    'left': (0x4b, 0x25, True), 'right': (0x4d, 0x27, True),
}
KEYS.update({str(n): (n + 1, 0x30 + n, False) for n in range(1, 10)})
BUTTONS = {'left': (0x0002, 0x0004, 0x01),
           'right': (0x0008, 0x0010, 0x02),
           'middle': (0x0020, 0x0040, 0x04)}


class ControlError(RuntimeError):
    pass


INPUT_LOCK_HELD_MESSAGE = (
    "Le verrou d’entrées est déjà détenu par un autre processus MinecraftIA (code input_lock_held). Cause probable : "
    "une autre session cliente garde ouvert son serveur « mc.py mcp --screen » ou « json --screen » (ou une "
    "commande d’opérateur est en cours). Fermez cette session ou arrêtez ce serveur, puis relancez. "
    "Aucune entrée n’a été envoyée."
)


class InputLockHeld(ControlError):
    """Le verrou d'entrées unique est détenu par un autre processus (ajout additif v1, 2026-12-15) ; ``code`` est le
    motif stable ``input_lock_held`` publié par le protocole."""

    code = "input_lock_held"


class MOUSEINPUT(C.Structure):
    _fields_ = [('dx', W.LONG), ('dy', W.LONG), ('mouseData', W.DWORD),
                ('dwFlags', W.DWORD), ('time', W.DWORD), ('dwExtraInfo', C.c_size_t)]


class KEYBDINPUT(C.Structure):
    _fields_ = [('wVk', W.WORD), ('wScan', W.WORD), ('dwFlags', W.DWORD),
                ('time', W.DWORD), ('dwExtraInfo', C.c_size_t)]


class HARDWAREINPUT(C.Structure):
    _fields_ = [('uMsg', W.DWORD), ('wParamL', W.WORD), ('wParamH', W.WORD)]


class INPUTUNION(C.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT), ('hi', HARDWAREINPUT)]


class INPUT(C.Structure):
    _anonymous_ = ('u',)
    _fields_ = [('type', W.DWORD), ('u', INPUTUNION)]


def validate_action(keys, buttons, seconds, dx, dy):
    if not math.isfinite(seconds) or not 0.02 <= seconds <= MAX_SECONDS:
        raise ValueError('Duration must be between 0.02 and 5 seconds.')
    if len(set(keys)) != len(keys) or any(k not in KEYS for k in keys):
        raise ValueError('Keys must be unique supported names: ' + ', '.join(KEYS))
    if len(set(buttons)) != len(buttons) or any(b not in BUTTONS for b in buttons):
        raise ValueError('Buttons must be unique: left, right, middle.')
    if any(isinstance(v, bool) or not isinstance(v, int) or abs(v) > 2000 for v in (dx, dy)):
        raise ValueError('Relative mouse totals must be integers from -2000 to 2000.')


def motion_steps(dx, dy, count):
    """Integer deltas whose sums are exact, including negative directions."""
    last_x = last_y = 0
    for i in range(1, count + 1):
        x, y = round(dx * i / count), round(dy * i / count)
        yield x - last_x, y - last_y
        last_x, last_y = x, y


class Windows:
    pointer_wait = PreciseWait()  # attente précise partagée : marge adaptative, aucune minuterie système modifiée

    def __init__(self):
        if os.name != 'nt':
            raise ControlError('This adapter requires Windows.')
        self.u = C.WinDLL('user32', use_last_error=True)
        self.k = C.WinDLL('kernel32', use_last_error=True)
        self.enum_cb = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self._bind(self.u, 'EnumWindows', [self.enum_cb, W.LPARAM], W.BOOL)
        self._bind(self.u, 'IsWindow', [W.HWND], W.BOOL)
        self._bind(self.u, 'IsWindowVisible', [W.HWND], W.BOOL)
        self._bind(self.u, 'IsIconic', [W.HWND], W.BOOL)
        self._bind(self.u, 'GetWindowTextLengthW', [W.HWND], C.c_int)
        self._bind(self.u, 'GetWindowTextW', [W.HWND, W.LPWSTR, C.c_int], C.c_int)
        self._bind(self.u, 'GetClassNameW', [W.HWND, W.LPWSTR, C.c_int], C.c_int)
        self._bind(self.u, 'GetWindowThreadProcessId', [W.HWND, C.POINTER(W.DWORD)], W.DWORD)
        self._bind(self.u, 'GetKeyboardLayout', [W.DWORD], W.HANDLE)
        self._bind(self.u, 'MapVirtualKeyExW', [W.UINT, W.UINT, W.HANDLE], W.UINT)
        self._bind(self.u, 'GetForegroundWindow', [], W.HWND)
        self._bind(self.u, 'SetForegroundWindow', [W.HWND], W.BOOL)
        self._bind(self.u, 'AttachThreadInput', [W.DWORD, W.DWORD, W.BOOL], W.BOOL)
        self._bind(self.u, 'GetAsyncKeyState', [C.c_int], C.c_short)
        self._bind(self.u, 'SendInput', [W.UINT, C.POINTER(INPUT), C.c_int], W.UINT)
        self._bind(self.u, 'GetClientRect', [W.HWND, C.POINTER(W.RECT)], W.BOOL)
        self._bind(self.u, 'ClientToScreen', [W.HWND, C.POINTER(W.POINT)], W.BOOL)
        self._bind(self.u, 'GetSystemMetrics', [C.c_int], C.c_int)
        self._bind(self.u, 'GetCursorPos', [C.POINTER(W.POINT)], W.BOOL)
        self._bind(self.u, 'WindowFromPoint', [W.POINT], W.HWND)
        self._bind(self.u, 'GetAncestor', [W.HWND, W.UINT], W.HWND)
        self._bind(self.u, 'SetCursorPos', [C.c_int, C.c_int], W.BOOL)
        self._bind(self.k, 'OpenProcess', [W.DWORD, W.BOOL, W.DWORD], W.HANDLE)
        self._bind(self.k, 'QueryFullProcessImageNameW', [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)], W.BOOL)
        self._bind(self.k, 'GetCurrentThreadId', [], W.DWORD)
        self._bind(self.k, 'CloseHandle', [W.HANDLE], W.BOOL)
        self._bind(self.k, 'CreateMutexW', [C.c_void_p, W.BOOL, W.LPCWSTR], W.HANDLE)
        self._bind(self.k, 'WaitForSingleObject', [W.HANDLE, W.DWORD], W.DWORD)
        self._bind(self.k, 'ReleaseMutex', [W.HANDLE], W.BOOL)
        if C.sizeof(INPUT) != (40 if C.sizeof(C.c_void_p) == 8 else 28):
            raise ControlError('Unexpected Win32 INPUT layout.')
        try:
            self._bind(self.u, 'SetProcessDpiAwarenessContext', [C.c_void_p], W.BOOL)
            self.u.SetProcessDpiAwarenessContext(C.c_void_p(-4))
        except AttributeError:
            self.u.SetProcessDPIAware()

    @staticmethod
    def _bind(lib, name, args, result):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result

    def pid(self, hwnd):
        value = W.DWORD()
        if not self.u.GetWindowThreadProcessId(hwnd, C.byref(value)):
            return 0
        return value.value

    def describe(self, hwnd):
        buf = C.create_unicode_buffer(self.u.GetWindowTextLengthW(hwnd) + 1)
        self.u.GetWindowTextW(hwnd, buf, len(buf))
        cls = C.create_unicode_buffer(256)
        self.u.GetClassNameW(hwnd, cls, len(cls))
        pid = self.pid(hwnd)
        proc = self.k.OpenProcess(0x1000, False, pid)
        exe = ''
        if proc:
            try:
                path, size = C.create_unicode_buffer(32768), W.DWORD(32768)
                if self.k.QueryFullProcessImageNameW(proc, 0, path, C.byref(size)):
                    exe = path.value
            finally:
                self.k.CloseHandle(proc)
        return {'hwnd': int(hwnd), 'pid': pid, 'title': buf.value,
                'class_name': cls.value, 'executable': exe,
                'foreground': self.u.GetForegroundWindow() == hwnd,
                'minimized': bool(self.u.IsIconic(hwnd))}

    def candidates(self):
        """Toutes les fenêtres visibles de premier niveau (sans filtre sur le titre)."""
        found = []
        def visit(hwnd, _):
            if self.u.IsWindowVisible(hwnd):
                found.append(self.describe(hwnd))
            return True
        callback = self.enum_cb(visit)
        if not self.u.EnumWindows(callback, 0):
            raise ControlError('Unable to enumerate game windows.')
        return found

    def games(self, criteria=None):
        return classify(self.candidates(), criteria or WindowCriteria())[0]

    def choose(self, hwnd=None, criteria=None):
        """Priorité : hwnd explicite, critères configurés, critères par défaut (voir window_selection)."""
        try:
            return select_window(self.candidates(), criteria, hwnd)
        except WindowSelectionError as exc:
            raise ControlError(str(exc)) from exc

    def focus(self, target):
        if target['minimized']:
            raise ControlError('Restore Minecraft from the taskbar first.')
        if not self.u.SetForegroundWindow(target['hwnd']):
            self._focus_attached(target['hwnd'])
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            if self.u.GetForegroundWindow() == target['hwnd']:
                return
            time.sleep(0.01)
        raise ControlError('Windows did not grant focus to Minecraft.')

    def _focus_attached(self, hwnd):
        """Second essai quand Windows refuse le premier plan : attache le thread courant à celui de la fenêtre au
        premier plan, redemande, puis détache toujours. Aucune touche n'est envoyée."""
        foreground = self.u.GetForegroundWindow()
        owner = self.u.GetWindowThreadProcessId(foreground, None) if foreground else 0
        current = self.k.GetCurrentThreadId()
        attached = bool(owner) and owner != current and bool(self.u.AttachThreadInput(current, owner, True))
        try:
            self.u.SetForegroundWindow(hwnd)
        finally:
            if attached:
                self.u.AttachThreadInput(current, owner, False)

    def guard_window(self, target):
        if (not self.u.IsWindow(target['hwnd']) or self.pid(target['hwnd']) != target['pid']
                or self.u.GetForegroundWindow() != target['hwnd'] or self.u.IsIconic(target['hwnd'])):
            raise ControlError('Minecraft lost focus or its window identity changed.')

    def check_stop(self):
        if self.down(0x77):
            STOP_FILE.touch()
        if STOP_FILE.exists():
            raise ControlError('Stopped: F8 or stop file.')

    def guard(self, target):
        self.check_stop()
        self.guard_window(target)
        if 'input_box' in target and self.client_box(target) != target['input_box']:
            raise ControlError('The game client rectangle changed during input.')
        if 'input_deadline' in target and time.monotonic() > target['input_deadline']:
            raise ControlError('Foreground confirmation is too old for input.')
        if 'input_cursor' in target:
            cursor = W.POINT()
            if (not self.u.GetCursorPos(C.byref(cursor))
                    or (cursor.x, cursor.y) != target['input_cursor']
                    or self.u.GetAncestor(self.u.WindowFromPoint(cursor), 2) != target['hwnd']):
                raise ControlError('The selected inventory slot lost the cursor or is covered.')

    def down(self, vk):
        return bool(self.u.GetAsyncKeyState(vk) & 0x8000)

    def preflight(self, target, keys, buttons):
        self.guard(target)
        # Existing modifiers could turn otherwise benign keys into OS shortcuts.
        vks = [0x10, 0x11, 0x12, 0x5b, 0x5c]
        thread = self.u.GetWindowThreadProcessId(target['hwnd'], None)
        layout = self.u.GetKeyboardLayout(thread)
        for name in set(keys) | {'w', 'a', 's', 'd', 'space', 'esc'}:
            scan, fallback, extended = KEYS[name]
            vks.append(self.u.MapVirtualKeyExW(scan | (0xe000 if extended else 0), 3, layout) or fallback)
        vks += [values[2] for values in BUTTONS.values()]
        if any(self.down(vk) for vk in vks):
            raise ControlError('Release physical keys/buttons before starting an action.')

    def _send(self, event):
        C.set_last_error(0)
        if self.u.SendInput(1, C.byref(event), C.sizeof(INPUT)) != 1:
            raise ControlError(
                f'SendInput failed (Win32 error {C.get_last_error()}); '
                'game may have a different privilege level.')

    def key(self, name, pressed):
        scan, _, extended = KEYS[name]
        flags = 0x0008 | (0x0001 if extended else 0) | (0 if pressed else 0x0002)
        item = INPUT(type=1)
        item.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        self._send(item)

    def button(self, name, pressed):
        flags = BUTTONS[name][0 if pressed else 1]
        item = INPUT(type=0)
        item.mi = MOUSEINPUT(0, 0, 0, flags, 0, 0)
        self._send(item)

    def move(self, dx, dy):
        if dx or dy:
            item = INPUT(type=0)
            item.mi = MOUSEINPUT(dx, dy, 0, 0x0001, 0, 0)
            self._send(item)

    # Ajouts du backend d'exécution par écran (E6.1) : entrées désignées par code physique du profil client
    # (scancode | EXTENDED_FLAG pour le clavier, MOUSE_CODE_BASE + indice pour la souris), sans table de noms.

    def key_code(self, code, pressed):
        """Touche clavier par scancode brut (``split_key_code``) : même événement que ``key`` sans passer par KEYS."""
        scan, extended = split_key_code(code)
        flags = 0x0008 | (0x0001 if extended else 0) | (0 if pressed else 0x0002)
        item = INPUT(type=1)
        item.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        self._send(item)

    def button_code(self, code, pressed):
        """Bouton de souris par code du profil : gauche, droit, milieu, puis les boutons latéraux X1 et X2
        (``key.mouse.4`` et ``key.mouse.5``, à qualifier). Tout autre bouton est refusé."""
        index = code - MOUSE_CODE_BASE if isinstance(code, int) else -1
        if index in (0, 1, 2):
            flags, data = BUTTONS[('left', 'right', 'middle')[index]][0 if pressed else 1], 0
        elif index in (3, 4):
            flags, data = (0x0080 if pressed else 0x0100), index - 2
        else:
            raise ControlError('Unsupported mouse button code.')
        item = INPUT(type=0)
        item.mi = MOUSEINPUT(0, 0, data, flags, 0, 0)
        self._send(item)

    def held_modifiers(self):
        """Modificateurs physiquement enfoncés (Maj, Ctrl, Alt, Windows) : ils feraient d'une touche un raccourci."""
        return [vk for vk in (0x10, 0x11, 0x12, 0x5b, 0x5c) if self.down(vk)]

    def point(self, target, x, y, settle=POINTER_SETTLE, *, guard_before=True, guard_after=True, wait=None):
        """Position a menu cursor using native game-client screenshot coordinates.

        ``settle`` : seconds waited after the move (default 50 ms, unchanged for every existing action). Batches pass
        their own shorter value. The wait is precise (perf_counter, bounded busy wait), never a bare ``time.sleep``
        rounded to the timer tick. ``guard_before`` / ``guard_after`` : a caller that guards immediately before
        (``ScreenInputs`` guards before every step) or after the move, with no input in between, drops the duplicate;
        the conversion and the move follow the check by microseconds, so no second guard sits between them."""
        if guard_before:
            self.guard(target)
        rect, point = W.RECT(), W.POINT(x, y)
        if not self.u.GetClientRect(target['hwnd'], C.byref(rect)):
            raise ControlError('Unable to locate the game client rectangle.')
        if not (0 <= x < rect.right and 0 <= y < rect.bottom):
            raise ValueError('Menu cursor point is outside the game client area.')
        if not self.u.ClientToScreen(target['hwnd'], C.byref(point)):
            raise ControlError('Unable to convert the menu cursor point.')
        if not self.u.SetCursorPos(point.x, point.y):
            raise ControlError('Unable to position the menu cursor.')
        (wait or self.pointer_wait)(settle)
        if guard_after:
            self.guard(target)
        return point.x, point.y

    def release(self, keys, buttons, on_released=None):
        errors = []
        for name in reversed(buttons):
            try:
                self.button(name, False)
                if on_released is not None:
                    on_released('button', name)
            except Exception as exc:
                errors.append(str(exc))
        for name in reversed(keys):
            try:
                self.key(name, False)
                if on_released is not None:
                    on_released('key', name)
            except Exception as exc:
                errors.append(str(exc))
        return errors

    def lock(self):
        handle = self.k.CreateMutexW(None, False, 'Local\\CodexMinecraftControl')
        if not handle:
            raise ControlError('Unable to create adapter mutex.')
        if self.k.WaitForSingleObject(handle, 0) not in (0, 0x80):
            self.k.CloseHandle(handle)
            raise InputLockHeld(INPUT_LOCK_HELD_MESSAGE)
        return handle

    def unlock(self, handle):
        self.k.ReleaseMutex(handle)
        self.k.CloseHandle(handle)

    def client_box(self, target):
        rect, point = W.RECT(), W.POINT(0, 0)
        if (not self.u.GetClientRect(target['hwnd'], C.byref(rect))
                or not self.u.ClientToScreen(target['hwnd'], C.byref(point))):
            raise ControlError('Unable to locate the game client rectangle.')
        if rect.right <= 0 or rect.bottom <= 0:
            raise ControlError('The game client rectangle is empty.')
        left, top, width, height = (self.u.GetSystemMetrics(index) for index in (76, 77, 78, 79))
        right, bottom = point.x + rect.right, point.y + rect.bottom
        if point.x < left or point.y < top or right > left + width or bottom > top + height:
            raise ControlError('The game client rectangle extends outside the desktop.')
        return (point.x, point.y, right, bottom)

    def frame(self, target):
        """Return a native client image, including while input is stopped."""
        self.guard_window(target)
        box = self.client_box(target)
        frame = ScreenCapture(self).grab(box)
        self.guard_window(target)
        if self.client_box(target) != box:
            raise ControlError('The game client rectangle changed during capture.')
        return frame

    def capture(self, target, destination, max_width=1600):
        frame = self.frame(target)
        original = frame.size
        frame = frame.resize_to_width(max_width)
        path = Path(destination).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.save(str(path))
        return {'path': str(path), 'source_size': list(original), 'image_size': list(frame.size)}


def perform(backend, target, keys, buttons, seconds, dx=0, dy=0, clock=time, ownership=None):
    """One bounded action. Every acquired input is released even on abort."""
    validate_action(keys, buttons, seconds, dx, dy)
    backend.preflight(target, keys, buttons)
    held_keys, held_buttons = [], []
    start = clock.monotonic()
    try:
        for index, key in enumerate(keys):
            backend.guard(target)
            held_keys.append(key)  # Include an attempted press if its result is uncertain.
            if ownership is not None:
                ownership[index] = 1
            backend.key(key, True)
        for index, button in enumerate(buttons, len(keys)):
            backend.guard(target)
            held_buttons.append(button)
            if ownership is not None:
                ownership[index] = 1
            backend.button(button, True)
        steps = max(1, math.ceil(seconds / 0.01))
        for i, (mx, my) in enumerate(motion_steps(dx, dy, steps), 1):
            backend.guard(target)
            backend.move(mx, my)
            deadline = start + seconds * i / steps
            while clock.monotonic() < deadline:
                backend.guard(target)
                clock.sleep(max(0.0, min(0.01, deadline - clock.monotonic())))
        backend.guard(target)
    finally:
        if ownership is None:
            errors = backend.release(held_keys, held_buttons)
        else:
            def clear_released(kind, name):
                index = keys.index(name) if kind == 'key' else len(keys) + buttons.index(name)
                ownership[index] = 0
            errors = backend.release(held_keys, held_buttons, on_released=clear_released)
        if errors:
            raise ControlError('Could not release every input: ' + '; '.join(errors))
    return {'elapsed_seconds': round(clock.monotonic() - start, 4),
            'keys': keys, 'buttons': buttons, 'mouse_delta': [dx, dy]}


def watchdog(reader, keys, buttons, ownership, timeout):
    """Independent cleanup if the action process dies or exceeds its time budget."""
    try:
        if reader.poll(timeout) and reader.recv() == 'released':
            return
    except EOFError:
        pass
    finally:
        reader.close()
    try:
        STOP_FILE.touch()
    finally:
        owned_keys = [k for i, k in enumerate(keys) if ownership[i]]
        owned_buttons = [b for i, b in enumerate(buttons, len(keys)) if ownership[i]]
        errors = Windows().release(owned_keys, owned_buttons)
        if errors:
            print('Watchdog cleanup: ' + '; '.join(errors), file=sys.stderr)



def run_action(backend, target, action):
    """Put independent cleanup around one action, including menu pointing."""
    ctx = MP.get_context('spawn')
    reader, writer = ctx.Pipe(duplex=False)
    ownership = ctx.RawArray('b', len(action.keys) + len(action.buttons))
    monitor = ctx.Process(target=watchdog, args=(reader, action.keys, action.buttons,
                                                 ownership, action.seconds + 2.0))
    try:
        monitor.start()
    except BaseException:
        reader.close()
        writer.close()
        raise
    reader.close()
    try:
        backend.preflight(target, action.keys, action.buttons)
        if action.point is not None:
            target = dict(target, input_cursor=backend.point(target, *action.point))
        return perform(backend, target, action.keys, action.buttons, action.seconds,
                       *action.delta, ownership=ownership)
    finally:
        try:
            if not any(ownership):
                writer.send('released')
        except (BrokenPipeError, EOFError):
            STOP_FILE.touch()
        finally:
            writer.close()
            monitor.join(3.0)
        if monitor.exitcode != 0:
            STOP_FILE.touch()
            raise ControlError('Input cleanup could not be confirmed.')
