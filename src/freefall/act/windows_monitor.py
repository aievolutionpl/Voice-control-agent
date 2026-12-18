"""Windows low-level input hooks. Only event kinds and Escape reach the agent."""
from __future__ import annotations

import ctypes as C
from contextlib import ExitStack
from ctypes import wintypes as W

from .interrupt import ESC_KEYCODE, UserInputMonitor
from .quartz import OUR_TAG

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
VK_ESCAPE = 0x1B
KEY_DOWN = {0x0100, 0x0104}  # WM_KEYDOWN, WM_SYSKEYDOWN
MOUSE_UP = {0x0202, 0x0205, 0x0208}  # left, right, middle
MOUSE_KINDS = {
    0x0200: "mouse_move",
    0x0201: "mouse_down",  # left
    0x0204: "mouse_down",  # right
    0x0207: "mouse_down",  # middle
    0x020B: "mouse_down",  # X button
    0x020A: "scroll",
    0x020E: "scroll",  # horizontal
}


# Win32 DWORDs stay 32-bit even when exercising callbacks on a Unix test host.
class _Keyboard(C.Structure):
    _fields_ = [
        ("vkCode", C.c_uint32), ("scanCode", C.c_uint32), ("flags", C.c_uint32),
        ("time", C.c_uint32), ("dwExtraInfo", C.c_size_t),
    ]


class _Mouse(C.Structure):
    _fields_ = [
        ("x", C.c_int32), ("y", C.c_int32), ("mouseData", C.c_uint32),
        ("flags", C.c_uint32), ("time", C.c_uint32), ("dwExtraInfo", C.c_size_t),
    ]


def _api():
    # Hook handles, callback results and extra info are pointer-sized on x64.
    proc = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]
    kernel.GetModuleHandleW.restype = W.HMODULE
    module = kernel.GetModuleHandleW(None)
    if not module:
        raise C.WinError(C.get_last_error())
    user = C.WinDLL("user32", use_last_error=True)
    user.SetWindowsHookExW.argtypes = [C.c_int, proc, W.HMODULE, W.DWORD]
    user.SetWindowsHookExW.restype = W.HANDLE
    user.UnhookWindowsHookEx.argtypes = [W.HANDLE]
    user.UnhookWindowsHookEx.restype = W.BOOL
    user.CallNextHookEx.argtypes = [W.HANDLE, C.c_int, W.WPARAM, W.LPARAM]
    user.CallNextHookEx.restype = C.c_ssize_t
    user.MsgWaitForMultipleObjectsEx.argtypes = [W.DWORD, C.POINTER(W.HANDLE), W.DWORD, W.DWORD, W.DWORD]
    user.MsgWaitForMultipleObjectsEx.restype = W.DWORD
    user.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
    user.PeekMessageW.restype = W.BOOL
    return user, module, proc


def run(monitor: UserInputMonitor) -> None:
    user, module, proc = _api()

    def hook(keyboard: bool):
        release = None

        @proc
        def listen(code, msg, ptr):
            nonlocal release
            try:
                if code == 0:  # HC_ACTION
                    if keyboard and msg in KEY_DOWN:
                        event = _Keyboard.from_address(ptr)
                        own = bool(event.flags & LLKHF_INJECTED) and event.dwExtraInfo == OUR_TAG
                        key = ESC_KEYCODE if event.vkCode == VK_ESCAPE else None
                        monitor.handle("key_down", key, own)
                    elif not keyboard and (msg in MOUSE_KINDS or msg in MOUSE_UP):
                        event = _Mouse.from_address(ptr)
                        own = bool(event.flags & LLMHF_INJECTED) and event.dwExtraInfo == OUR_TAG
                        previous, release = release, None
                        if msg in MOUSE_UP:
                            if own:
                                release = (event.x, event.y, event.time)
                        else:
                            # Releasing mouse capture can synthesize one stationary
                            # WM_MOUSEMOVE (observed under Wine). Never discard a
                            # hardware event or even one pixel of actual motion.
                            echo = (
                                msg == 0x0200 and previous is not None
                                and event.flags == LLMHF_INJECTED and event.dwExtraInfo == 0
                                and (event.x, event.y) == previous[:2]
                                and 0 <= event.time - previous[2] <= 50
                            )
                            if not echo:
                                monitor.handle(MOUSE_KINDS[msg], None, own)
            except Exception:
                # ctypes callbacks cannot propagate exceptions to the pump.
                monitor.error = "Windows input callback failed"
                monitor.killswitch.trigger(monitor.error)
                monitor._stopping.set()
            return user.CallNextHookEx(None, code, msg, ptr)
        return listen

    # Keep both callback objects alive until the installing thread removes the
    # hooks, including when registration fails halfway through.
    hooks = [(WH_KEYBOARD_LL, hook(True)), (WH_MOUSE_LL, hook(False))]
    with ExitStack() as cleanup:
        for kind, callback in hooks:
            handle = user.SetWindowsHookExW(kind, callback, module, 0)
            if not handle:
                raise C.WinError(C.get_last_error())
            cleanup.callback(user.UnhookWindowsHookEx, handle)
        monitor._ready.set()
        msg = W.MSG()
        while not monitor._stopping.is_set():
            # Wake immediately for hooks and at least every 100 ms for stop().
            # PeekMessage dispatches the sent messages carrying hook callbacks.
            result = user.MsgWaitForMultipleObjectsEx(0, None, 100, 0x04FF, 0x04)  # QS_ALLINPUT, MWMO_INPUTAVAILABLE
            if result == 0xFFFFFFFF:  # WAIT_FAILED
                err = C.get_last_error()
                monitor.error = f"Windows input monitor failed ({err})"
                monitor.killswitch.trigger(monitor.error)
                raise C.WinError(err)
            if result == 0 and user.PeekMessageW(C.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                if msg.message == 0x0012:  # WM_QUIT
                    monitor.error = "input monitor message loop exited"
                    monitor.killswitch.trigger(monitor.error)
                    raise RuntimeError(monitor.error)
