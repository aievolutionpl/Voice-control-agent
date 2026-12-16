"""Global Windows hotkeys (Push-to-Talk/Dictate, Mute, Mini panel toggle)."""
from __future__ import annotations

import ctypes as C
import sys
import threading
from ctypes import wintypes as W
from functools import cache
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# (id, modifiers, virtual_key, action_name, display_label)
DEFAULT_BINDINGS: tuple[tuple[int, int, int, str, str], ...] = (
    (1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("D"), "dictate", "Ctrl+Alt+D"),
    (2, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("M"), "mute", "Ctrl+Alt+M"),
    (3, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x20, "mini", "Ctrl+Alt+Space"),
)
_ID_TO_ACTION = {hid: action for hid, _, _, action, _ in DEFAULT_BINDINGS}


@cache
def _win32():
    user = C.WinDLL("user32", use_last_error=True)
    user.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
    user.RegisterHotKey.restype = W.BOOL
    user.UnregisterHotKey.argtypes = [W.HWND, C.c_int]
    user.UnregisterHotKey.restype = W.BOOL
    user.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
    user.GetMessageW.restype = C.c_int
    user.PostThreadMessageW.argtypes = [W.DWORD, W.UINT, W.WPARAM, W.LPARAM]
    user.PostThreadMessageW.restype = W.BOOL
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentThreadId.argtypes = []
    kernel.GetCurrentThreadId.restype = W.DWORD
    return user, kernel


class GlobalHotkeys:
    """Register global Windows hotkeys on a dedicated thread and emit action names."""

    def __init__(self, on_action: Callable[[str], None], bindings=DEFAULT_BINDINGS):
        self.on_action = on_action
        self.bindings = bindings
        self.registered: list[int] = []
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self._ready = threading.Event()
        self._stopping = threading.Event()

    def _run(self) -> None:
        if sys.platform != "win32":
            self.error = "Global hotkeys require Windows."
            self._ready.set()
            return
        try:
            user, kernel = _win32()
            self._tid = int(kernel.GetCurrentThreadId())
            id_to_action = {hid: action for hid, _, _, action, _ in self.bindings}
            failed = []
            for hid, mods, vk, _action, label in self.bindings:
                if user.RegisterHotKey(None, hid, mods, vk):
                    self.registered.append(hid)
                else:
                    failed.append(label)
            if not self.registered:
                self.error = f"Could not register global hotkeys ({', '.join(failed)})."
                return
            if failed:
                self.error = f"Some hotkeys are already in use: {', '.join(failed)}"
        except Exception as exc:
            self.error = f"Global hotkeys failed: {exc}"
            return
        finally:
            self._ready.set()

        msg = W.MSG()
        try:
            while not self._stopping.is_set():
                res = user.GetMessageW(C.byref(msg), None, 0, 0)
                if res <= 0 or msg.message == WM_QUIT:
                    break
                if msg.message == WM_HOTKEY:
                    action = id_to_action.get(int(msg.wParam))
                    if action:
                        try:
                            self.on_action(action)
                        except Exception:
                            pass
        finally:
            for hid in list(self.registered):
                try:
                    user.UnregisterHotKey(None, hid)
                except Exception:
                    pass
            self.registered.clear()

    def start(self) -> "GlobalHotkeys":
        if self._thread is not None:
            return self
        self._stopping.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="freefall-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def stop(self) -> None:
        self._stopping.set()
        if sys.platform == "win32" and self._tid is not None:
            try:
                user, _ = _win32()
                user.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._tid = None
