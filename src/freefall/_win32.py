"""Shared Win32 helpers for DPI awareness, input tagging, elevation checks, and HWND helpers.

ctypes only: no external dependency, safe to import on any platform.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

# Marks our own injected events in dwExtraInfo so the low-level input hook can
# distinguish agent input from real user input.
OUR_TAG = 0x05C7D1FE

_PER_MONITOR_AWARE_V2 = -4
_PER_MONITOR_AWARE = -3
_DPI_AWARE = False


def ensure_dpi_aware() -> None:
    """Put the calling thread/process in per-monitor DPI-aware mode once."""
    global _DPI_AWARE
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    set_thread = getattr(user32, "SetThreadDpiAwarenessContext", None)
    if set_thread:
        if set_thread(ctypes.c_void_p(_PER_MONITOR_AWARE_V2)) or set_thread(ctypes.c_void_p(_PER_MONITOR_AWARE)):
            _DPI_AWARE = True
            return
    if _DPI_AWARE:
        return
    set_process = getattr(user32, "SetProcessDpiAwarenessContext", None)
    if set_process and set_process(ctypes.c_void_p(_PER_MONITOR_AWARE_V2)):
        _DPI_AWARE = True
        return
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        per_monitor = 2
        if shcore.SetProcessDpiAwareness(per_monitor) != 0:
            current = ctypes.c_int()
            if shcore.GetProcessDpiAwareness(None, ctypes.byref(current)) != 0 or current.value != per_monitor:
                raise RuntimeError("Per-monitor DPI awareness unavailable. Run in a fresh Python process.")
    except OSError:
        pass
    _DPI_AWARE = True


def is_process_elevated() -> bool:
    """Return True when the current Windows process holds an elevated token."""
    if sys.platform != "win32":
        return False
    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        token = wintypes.HANDLE()
        # TOKEN_QUERY = 0x0008, TokenElevation = 20
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return False
        try:
            elevation = wintypes.DWORD()
            ret_len = wintypes.DWORD()
            ok = advapi32.GetTokenInformation(
                token, 20, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(ret_len)
            )
            return bool(ok and elevation.value)
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return False


def is_foreground_elevated() -> bool:
    """Best-effort check whether the foreground window is elevated (UIPI barrier)."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return False
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        proc = kernel32.OpenProcess(0x1000, False, pid.value)
        if not proc:
            # Access denied when a non-elevated caller queries an elevated process.
            return ctypes.get_last_error() == 5 and not is_process_elevated()
        try:
            token = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(proc, 0x0008, ctypes.byref(token)):
                return ctypes.get_last_error() == 5 and not is_process_elevated()
            try:
                elevation = wintypes.DWORD()
                ret_len = wintypes.DWORD()
                ok = advapi32.GetTokenInformation(
                    token, 20, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(ret_len)
                )
                return bool(ok and elevation.value) and not is_process_elevated()
            finally:
                kernel32.CloseHandle(token)
        finally:
            kernel32.CloseHandle(proc)
    except Exception:
        return False
