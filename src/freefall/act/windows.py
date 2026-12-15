"""Post the executor's events to the foreground Windows desktop with SendInput.

Key names are portable. The Quartz keycodes and flags in OSEvent are not:
Windows tracks modifier state from the ordered key-down and key-up events.
"""
from __future__ import annotations

import ctypes as C
import math
import time
from ctypes import wintypes

from ..window_target import WindowTarget, matches
from .events import OSEvent
from .quartz import OUR_TAG


# Use exact Win32 widths even in tests on hosts where sizeof(long) is 8.
class _Mouse(C.Structure):
    _fields_ = [
        ("dx", C.c_int32), ("dy", C.c_int32), ("mouseData", C.c_uint32),
        ("dwFlags", C.c_uint32), ("time", C.c_uint32), ("dwExtraInfo", C.c_size_t),
    ]


class _Keyboard(C.Structure):
    _fields_ = [
        ("wVk", C.c_uint16), ("wScan", C.c_uint16), ("dwFlags", C.c_uint32),
        ("time", C.c_uint32), ("dwExtraInfo", C.c_size_t),
    ]


class _Payload(C.Union):
    _fields_ = [("mi", _Mouse), ("ki", _Keyboard)]


class _Input(C.Structure):
    _anonymous_ = ("payload",)
    _fields_ = [("type", C.c_uint32), ("payload", _Payload)]


_MOVE, _WHEEL, _HWHEEL, _VIRTUAL_DESK, _ABSOLUTE = 0x0001, 0x0800, 0x1000, 0x4000, 0x8000
_BUTTONS = {"left": (0x02, 0x04), "right": (0x08, 0x10), "middle": (0x20, 0x40)}
_WHEEL_DELTA = 120
_EXTENDED, _KEYUP, _UNICODE = 0x01, 0x02, 0x04
_VK = {
    "delete": 0x08, "tab": 0x09, "return": 0x0D, "capslock": 0x14, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "forwarddelete": 0x2E,
    "help": 0x2F, "cmd": 0x5B, "rightcmd": 0x5C,
    "shift": 0xA0, "rightshift": 0xA1, "control": 0xA2, "rightcontrol": 0xA3,
    "option": 0xA4, "rightoption": 0xA5, "mute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    **{f"f{n}": 0x70 + n - 1 for n in range(1, 13)},
}
_EXTENDED_KEYS = {
    "pageup", "pagedown", "end", "home", "left", "up", "right", "down", "forwarddelete",
    "cmd", "rightcmd", "rightcontrol", "rightoption", "mute", "volumedown", "volumeup",
}


def _user32():
    from ..capture.windows import ensure_dpi_awareness

    ensure_dpi_awareness()
    user = C.WinDLL("user32")
    user.SendInput.argtypes = [C.c_uint, C.POINTER(_Input), C.c_int]
    user.SendInput.restype = C.c_uint
    user.GetSystemMetrics.argtypes = [C.c_int]
    user.GetSystemMetrics.restype = C.c_int
    user.GetCursorPos.argtypes = [C.POINTER(wintypes.POINT)]
    user.GetCursorPos.restype = wintypes.BOOL
    user.GetAsyncKeyState.argtypes = [C.c_int]
    user.GetAsyncKeyState.restype = C.c_short
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = C.c_void_p
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [C.c_void_p, C.POINTER(C.c_uint32)]
    user.GetWindowThreadProcessId.restype = C.c_uint32
    user.GetKeyboardLayout.argtypes = [C.c_uint32]
    user.GetKeyboardLayout.restype = C.c_void_p
    user.VkKeyScanExW.argtypes = [C.c_wchar, C.c_void_p]
    user.VkKeyScanExW.restype = C.c_short
    return user


def _absolute(point: float, origin: int, size: int) -> int:
    # Aim inside the target pixel's interval in the 16-bit absolute space.
    pixel = math.floor(point) - origin
    if not 0 <= pixel < size <= 65536:
        raise ValueError("pointer outside the addressable Windows desktop")
    # Round the center to the nearest integer, ties down for a 65536px span.
    return math.ceil((pixel + 0.5) * 65536 / size - 0.5)


def _mouse(flags: int, x: int = 0, y: int = 0, data: int = 0) -> _Input:
    return _Input(type=0, mi=_Mouse(x, y, data, flags, 0, OUR_TAG))


def _keyboard(vk: int, scan: int, flags: int) -> _Input:
    return _Input(type=1, ki=_Keyboard(vk, scan, flags, 0, OUR_TAG))


class WindowsBackend:
    name = "windows"

    def __init__(self, target: WindowTarget | None = None) -> None:
        self.user = _user32()
        self.target = target
        self.down_codes: dict[str, int] = {}

    def _check_target(self) -> None:
        if self.target is not None and not matches(self.target):
            raise OSError("The selected window is no longer active.")

    def _check_hit(self, point: wintypes.POINT) -> None:
        if self.target is not None:
            hit = self.user.WindowFromPoint(point)
            # GA_ROOT accepts a child control but never a sibling or owned popup.
            if not hit or self.user.GetAncestor(hit, 2) != self.target.hwnd:
                raise OSError("The pointer destination is outside the selected window or covered.")

    def _check_shortcut(self, key: str) -> None:
        # A foreground check alone cannot prevent a shortcut that Windows
        # intercepts globally. Reject the triggering key before SendInput.
        alt = "option" in self.down_codes or "rightoption" in self.down_codes
        ctrl = "control" in self.down_codes or "rightcontrol" in self.down_codes
        if (key in {"cmd", "rightcmd"}
                or (alt and key in {"tab", "escape", "f4", "space"})
                or (ctrl and key == "escape")
                or (alt and ctrl and key == "forwarddelete")):
            raise OSError("This system shortcut is unavailable while locked to a window.")

    def text_target(self) -> int:
        self._check_target()
        window = self.user.GetForegroundWindow()
        if not window:
            raise OSError("no foreground window for text input")
        return window

    def _check_pointer(self, e: OSEvent) -> None:
        # SendInput can succeed while ClipCursor or a display change prevents
        # the pointer reaching the intended location. Never click elsewhere.
        positioned = e.x is not None and e.y is not None
        if not positioned and self.target is None:
            return  # explicit hold at the cursor
        point = wintypes.POINT()
        if not self.user.GetCursorPos(C.byref(point)) or (
            positioned and (point.x, point.y) != (math.floor(e.x), math.floor(e.y))
        ):
            raise OSError("pointer did not reach the requested screen position")
        self._check_hit(point)

    def _send(self, *inputs: _Input) -> None:
        if not inputs:
            return
        batch = (_Input * len(inputs))(*inputs)
        sent = self.user.SendInput(len(batch), batch, C.sizeof(_Input))
        if sent != len(batch):
            # Unicode packets are paired down/up in a batch, outside HeldState.
            # If a partial write ends on down, try only its matching release.
            if sent % 2 and inputs[0].type == 1 and inputs[0].ki.dwFlags == _UNICODE:
                self.user.SendInput(1, C.byref(inputs[sent]), C.sizeof(_Input))
            raise OSError("Windows SendInput failed. Check the target window's permissions and desktop.")

    def _virtual_key(self, key: str) -> int:
        if key in _VK:
            return _VK[key]
        if len(key) != 1:
            raise ValueError(f"unsupported Windows key: {key}")
        if key.isascii() and key.isalnum():
            return ord(key.upper())
        # OEM punctuation varies with the *target window's* keyboard layout.
        # Never silently add modifiers to a shortcut the safety gate checked.
        window = self.user.GetForegroundWindow()
        thread = self.user.GetWindowThreadProcessId(window, None) if window else None
        layout = self.user.GetKeyboardLayout(thread) if thread else None
        code = self.user.VkKeyScanExW(key, layout) if layout else -1
        if not 0 < code <= 0xFF:
            raise ValueError("key unavailable without modifiers in active layout")
        return code

    def post(self, e: OSEvent) -> None:
        # Always allow cleanup releases if another window takes focus mid-chord.
        if e.kind not in {"key_up", "mouse_up", "sleep"}:
            self._check_target()
        # SendInput inherits existing modifiers. A key held before the hook
        # started (or during confirmation) could turn plain input into a
        # different shortcut. Never release a key we didn't press.
        if not self.down_codes and e.kind in {"key_down", "unicode", "mouse_down", "scroll"}:
            if any(self.user.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
                raise OSError("release Shift, Ctrl, Alt and Windows keys before starting input")
        if e.kind in {"mouse_move", "mouse_drag"}:
            metric = self.user.GetSystemMetrics
            # SM_X/YVIRTUALSCREEN and SM_CX/CYVIRTUALSCREEN include all monitors.
            x = _absolute(e.x, metric(76), metric(78))
            y = _absolute(e.y, metric(77), metric(79))
            self._check_hit(wintypes.POINT(math.floor(e.x), math.floor(e.y)))
            self._send(_mouse(_MOVE | _ABSOLUTE | _VIRTUAL_DESK, x, y))
        elif e.kind in {"mouse_down", "mouse_up"}:
            # plan_events moves before a click. Release at the current pointer
            # even if the display configuration changed during a drag.
            if e.kind == "mouse_down":
                self._check_pointer(e)
            down, up = _BUTTONS[e.button]
            self._send(_mouse(down if e.kind == "mouse_down" else up))
        elif e.kind == "scroll":
            # Positive Windows wheel deltas scroll up or right. WM_MOUSEWHEEL
            # carries a signed 16-bit value, so reject distances that wrap.
            if max(abs(e.dx), abs(e.dy)) * _WHEEL_DELTA > 32767:
                raise ValueError("scroll distance exceeds Windows wheel range")
            self._check_pointer(e)
            self._send(*(_mouse(flag, data=lines * _WHEEL_DELTA)
                         for flag, lines in ((_WHEEL, e.dy), (_HWHEEL, -e.dx)) if lines))
        elif e.kind in {"key_down", "key_up"}:
            key = e.key
            if self.target is not None and e.kind == "key_down":
                self._check_shortcut(key)
            code = self.down_codes.get(key) or self._virtual_key(key)
            flags = _EXTENDED if key in _EXTENDED_KEYS else 0
            if e.kind == "key_down":
                self._send(_keyboard(code, 0, flags))
                self.down_codes[key] = code
            else:
                self._send(_keyboard(code, 0, flags | _KEYUP))
                self.down_codes.pop(key, None)
        elif e.kind == "unicode":
            # KEYEVENTF_UNICODE sends UTF-16 units directly, including surrogate
            # pairs. The clipboard and the user's active layout stay untouched.
            raw = (e.text or "").encode("utf-16-le")
            units = (C.c_uint16 * (len(raw) // 2)).from_buffer_copy(raw)
            self._send(*(_keyboard(0, unit, flags) for unit in units for flags in (_UNICODE, _UNICODE | _KEYUP)))
        elif e.kind == "sleep":
            time.sleep(e.ms / 1000)
        else:
            raise ValueError(f"unknown event kind {e.kind}")
