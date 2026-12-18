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


# Pause between typed characters in Drive mode, each in its own SendInput call.
# Sending one burst of KEYEVENTF_UNICODE events drops/repeats characters on
# Windows 11 Notepad and Electron apps (upstream #939 / #1260).
TYPE_GAP_S = 0.015
_MAX_TYPE_CHARS = 1_000
_LINES_PER_NOTCH = 3

# Window messages used in Windows Preview Background mode
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_CHAR = 0x0102
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_WM_MBUTTONDOWN = 0x0207
_WM_MBUTTONUP = 0x0208
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSEHWHEEL = 0x020E
_MK_LBUTTON = 0x0001
_MK_RBUTTON = 0x0002
_MK_MBUTTON = 0x0010


class _GuiThreadInfo(C.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("active", wintypes.HWND), ("focus", wintypes.HWND),
        ("capture", wintypes.HWND), ("menu", wintypes.HWND),
        ("moveSize", wintypes.HWND), ("caret", wintypes.HWND), ("rect", wintypes.RECT),
    ]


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
    if hasattr(user, "PostMessageW"):
        user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.PostMessageW.restype = wintypes.BOOL
    if hasattr(user, "ScreenToClient"):
        user.ScreenToClient.argtypes = [wintypes.HWND, C.POINTER(wintypes.POINT)]
        user.ScreenToClient.restype = wintypes.BOOL
    if hasattr(user, "GetGUIThreadInfo"):
        user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, C.POINTER(_GuiThreadInfo)]
        user.GetGUIThreadInfo.restype = wintypes.BOOL
    if hasattr(user, "MapVirtualKeyW"):
        user.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        user.MapVirtualKeyW.restype = wintypes.UINT
    return user


def _point_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _key_lparam(msg: int, scan: int, extended: bool) -> int:
    lparam = 1 | ((scan & 0xFF) << 16)
    if extended:
        lparam |= 1 << 24
    if msg == _WM_KEYUP:
        lparam |= (1 << 30) | (1 << 31)
    return lparam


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
    max_type_chars = _MAX_TYPE_CHARS

    def __init__(
        self,
        target: WindowTarget | None = None,
        *,
        background: bool = False,
        type_gap_s: float = TYPE_GAP_S,
    ) -> None:
        self.user = _user32()
        self.target = target
        self.background = bool(background)
        self.type_gap_s = max(0.0, float(type_gap_s))
        self.down_codes: dict[str, int] = {}
        self._bg_pointer: tuple[float, float] | None = None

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
        if self.background and self.target is not None:
            return self._background_key_hwnd()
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

    # ── Windows Preview Background messaging (physical pointer untouched) ──

    def _background_root(self) -> int:
        if self.target is None:
            raise OSError("Background mode requires a selected target window.")
        return int(self.target.hwnd)

    def _background_mouse_target(self, x: float, y: float) -> tuple[int, int, int]:
        root = self._background_root()
        pt = wintypes.POINT(math.floor(x), math.floor(y))
        hit = self.user.WindowFromPoint(pt)
        if not hit or self.user.GetAncestor(hit, 2) != root:
            raise OSError("The pointer destination is outside the selected window or covered.")
        client = wintypes.POINT(pt.x, pt.y)
        if hasattr(self.user, "ScreenToClient"):
            self.user.ScreenToClient(hit, C.byref(client))
        return int(hit), int(client.x), int(client.y)

    def _background_key_hwnd(self) -> int:
        root = self._background_root()
        if hasattr(self.user, "GetGUIThreadInfo"):
            tid = self.user.GetWindowThreadProcessId(root, None)
            if tid:
                info = _GuiThreadInfo(cbSize=C.sizeof(_GuiThreadInfo))
                if self.user.GetGUIThreadInfo(tid, C.byref(info)):
                    for candidate in (info.focus, info.caret, info.active):
                        if candidate and self.user.GetAncestor(candidate, 2) == root:
                            return int(candidate)
        return root

    def _post_bg(self, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        if not hasattr(self.user, "PostMessageW"):
            raise OSError("Windows PostMessageW unavailable")
        if not self.user.PostMessageW(hwnd, msg, wparam, lparam):
            raise OSError("Windows PostMessageW failed for target window")

    def _post_background(self, e: OSEvent) -> None:
        if e.kind in {"mouse_move", "mouse_drag"}:
            if e.x is None or e.y is None:
                return
            self._background_mouse_target(e.x, e.y)
            self._bg_pointer = (float(e.x), float(e.y))
            return
        if e.kind in {"mouse_down", "mouse_up"}:
            pos = (e.x, e.y) if e.x is not None and e.y is not None else self._bg_pointer
            if pos is None:
                raise OSError("Background mouse event requires screen coordinates")
            hwnd, cx, cy = self._background_mouse_target(pos[0], pos[1])
            lparam = _point_lparam(cx, cy)
            msg_map = {
                ("left", "mouse_down"): (_WM_LBUTTONDOWN, _MK_LBUTTON),
                ("left", "mouse_up"): (_WM_LBUTTONUP, 0),
                ("right", "mouse_down"): (_WM_RBUTTONDOWN, _MK_RBUTTON),
                ("right", "mouse_up"): (_WM_RBUTTONUP, 0),
                ("middle", "mouse_down"): (_WM_MBUTTONDOWN, _MK_MBUTTON),
                ("middle", "mouse_up"): (_WM_MBUTTONUP, 0),
            }
            if (e.button, e.kind) not in msg_map:
                raise ValueError(f"unknown mouse button {e.button!r}")
            msg, wparam = msg_map[(e.button, e.kind)]
            self._post_bg(hwnd, msg, wparam, lparam)
            return
        if e.kind == "scroll":
            pos = (e.x, e.y) if e.x is not None and e.y is not None else self._bg_pointer
            if pos is None:
                raise OSError("Background scroll requires screen coordinates")
            hwnd, _, _ = self._background_mouse_target(pos[0], pos[1])
            per_line = _WHEEL_DELTA // _LINES_PER_NOTCH
            if max(abs(e.dx), abs(e.dy)) * per_line > 32767:
                raise ValueError("scroll distance exceeds Windows wheel range")
            lparam = _point_lparam(math.floor(pos[0]), math.floor(pos[1]))
            if e.dy:
                self._post_bg(hwnd, _WM_MOUSEWHEEL, (int(e.dy * per_line) & 0xFFFF) << 16, lparam)
            if e.dx:
                self._post_bg(hwnd, _WM_MOUSEHWHEEL, (int(-e.dx * per_line) & 0xFFFF) << 16, lparam)
            return
        if e.kind in {"key_down", "key_up"}:
            key = e.key or ""
            if key in {"shift", "rightshift", "control", "rightcontrol", "option", "rightoption", "cmd", "rightcmd"}:
                raise OSError("Modifier shortcuts require Drive mode; Background mode posts target window messages only.")
            hwnd = self._background_key_hwnd()
            if len(key) == 1 and key not in _VK:
                if e.kind == "key_down":
                    self._post_bg(hwnd, _WM_CHAR, ord(key), 1)
                return
            vk = self._virtual_key(key)
            scan = int(self.user.MapVirtualKeyW(vk, 0)) & 0xFF if hasattr(self.user, "MapVirtualKeyW") else 0
            msg = _WM_KEYDOWN if e.kind == "key_down" else _WM_KEYUP
            self._post_bg(hwnd, msg, vk, _key_lparam(msg, scan, key in _EXTENDED_KEYS))
            return
        if e.kind == "unicode":
            hwnd = self._background_key_hwnd()
            text = (e.text or "").replace("\r\n", "\n")
            for ch in text:
                if ch in ("\n", "\r"):
                    self._post_bg(hwnd, _WM_KEYDOWN, _VK["return"], _key_lparam(_WM_KEYDOWN, 0, False))
                    self._post_bg(hwnd, _WM_KEYUP, _VK["return"], _key_lparam(_WM_KEYUP, 0, False))
                elif ch == "\t":
                    self._post_bg(hwnd, _WM_KEYDOWN, _VK["tab"], _key_lparam(_WM_KEYDOWN, 0, False))
                    self._post_bg(hwnd, _WM_KEYUP, _VK["tab"], _key_lparam(_WM_KEYUP, 0, False))
                else:
                    raw = ch.encode("utf-16-le")
                    for i in range(0, len(raw), 2):
                        unit = raw[i] | (raw[i + 1] << 8)
                        self._post_bg(hwnd, _WM_CHAR, unit, 1)
            return
        if e.kind == "sleep":
            time.sleep(e.ms / 1000)
            return
        raise ValueError(f"unknown event kind {e.kind}")

    def post(self, e: OSEvent) -> None:
        if self.background and self.target is not None:
            self._post_background(e)
            return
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
            # One character (surrogate pair kept together) per SendInput call,
            # TYPE_GAP_S apart (upstream #939 / #1260). Also send VK_RETURN /
            # VK_TAB explicitly when present so controls react reliably.
            text = (e.text or "").replace("\r\n", "\n")
            for n, ch in enumerate(text):
                if n:
                    if self.type_gap_s:
                        time.sleep(self.type_gap_s)
                    self._check_target()
                if ch in ("\n", "\r"):
                    code = _VK["return"]
                    self._send(_keyboard(code, 0, 0), _keyboard(code, 0, _KEYUP))
                elif ch == "\t":
                    code = _VK["tab"]
                    self._send(_keyboard(code, 0, 0), _keyboard(code, 0, _KEYUP))
                else:
                    raw = ch.encode("utf-16-le")
                    units = (C.c_uint16 * (len(raw) // 2)).from_buffer_copy(raw)
                    self._send(*(_keyboard(0, unit, flags) for unit in units for flags in (_UNICODE, _UNICODE | _KEYUP)))
        elif e.kind == "sleep":
            time.sleep(e.ms / 1000)
        else:
            raise ValueError(f"unknown event kind {e.kind}")
