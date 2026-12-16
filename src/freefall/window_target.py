"""Choose a local Windows window. Titles are display text, never identifiers."""
from __future__ import annotations

import ctypes as C
import ntpath
import os
import time
from ctypes import wintypes as W
from dataclasses import dataclass
from functools import cache

from .capture.windows import ensure_dpi_awareness
from .types import DisplayGeometry


@dataclass(frozen=True)
class WindowTarget:
    hwnd: int
    pid: int
    exe: str
    title: str

    @property
    def label(self) -> str:
        # Distinguish documents with identical names, even in the same process.
        title = "".join(c if c.isprintable() else " " for c in self.title)
        title = " ".join(title.split())
        if len(title) > 60:
            title = title[:59] + "…"
        return f"{self.exe} · {title or 'Untitled'} [{self.hwnd:X}]"


@cache
def _native():
    kernel = C.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = W.BOOL
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.CloseHandle.restype = W.BOOL
    dwm = C.WinDLL("dwmapi")
    dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
    dwm.DwmGetWindowAttribute.restype = W.LONG
    user = C.WinDLL("user32")
    user.ShowWindowAsync.argtypes = [W.HWND, C.c_int]
    user.ShowWindowAsync.restype = W.BOOL
    return kernel, dwm, user


def _executable(pid: int) -> str:
    kernel, _, _ = _native()
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = W.DWORD(32768)
        path = C.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(handle, 0, path, C.byref(size)):
            return ntpath.basename(path.value).lower()
        return ""
    finally:
        kernel.CloseHandle(handle)


def _cloaked(hwnd: int) -> bool:
    _, dwm, _ = _native()
    value = W.DWORD()
    # Hidden UWP frames and windows on other virtual desktops can still
    # have WS_VISIBLE. Some compatibility layers do not implement DWM.
    status = dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(value), C.sizeof(value))
    return status == 0 and bool(value.value)


def _pid(hwnd: int) -> int:
    import win32process

    return win32process.GetWindowThreadProcessId(hwnd)[1]


def _available(gui, target: WindowTarget) -> bool:
    return bool(target.hwnd and target.pid and target.pid != os.getpid()
                and gui.IsWindowVisible(target.hwnd) and gui.IsWindowEnabled(target.hwnd)
                and _pid(target.hwnd) == target.pid)


def list_targets() -> list[WindowTarget]:
    """Enumerate eligible windows in Z order. Missing or inaccessible apps are skipped."""
    try:
        import win32gui as gui
    except ImportError:
        return []

    targets = []
    executables = {}

    def visit(hwnd, _):
        try:
            if not gui.IsWindowVisible(hwnd) or not gui.IsWindowEnabled(hwnd):
                return True
            pid = _pid(hwnd)
            owner = gui.GetAncestor(hwnd, 3)  # GA_ROOTOWNER, including owned popups
            if not pid or pid == os.getpid() or (owner and owner != hwnd and _pid(owner) == os.getpid()):
                return True
            if gui.GetWindowLong(hwnd, -20) & (0x80 | 0x08000000):  # TOOLWINDOW / NOACTIVATE
                return True
            if gui.GetClassName(hwnd) in {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}:
                return True
            if _cloaked(hwnd):
                return True
            if pid not in executables:
                executables[pid] = _executable(pid)
            if executables[pid]:
                targets.append(WindowTarget(hwnd, pid, executables[pid], gui.GetWindowText(hwnd)))
        except Exception:
            # An app can exit at any point in enumeration.
            pass
        return True

    try:
        gui.EnumWindows(visit, None)
    except Exception:
        return []
    return targets


def matches(target: WindowTarget) -> bool:
    """Verify the actual foreground handle and owner on every input."""
    try:
        import win32gui as gui

        return bool(gui.GetForegroundWindow() == target.hwnd and _available(gui, target)
                    and not gui.IsIconic(target.hwnd))
    except Exception:
        return False


def activate(target: WindowTarget) -> bool:
    """One ordinary focus request after user consent. Respect Windows focus restrictions."""
    try:
        import win32gui as gui

        if not _available(gui, target) or _cloaked(target.hwnd):
            return False
        if gui.IsIconic(target.hwnd):
            _, _, user = _native()
            user.ShowWindowAsync(target.hwnd, 9)  # SW_RESTORE, never block on a hung process
            deadline = time.monotonic() + 0.5
            while gui.IsIconic(target.hwnd):
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.01)
        if matches(target):
            return True
        if not _available(gui, target):
            return False
        gui.SetForegroundWindow(target.hwnd)
        deadline = time.monotonic() + 0.2
        while not matches(target):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True
    except Exception:
        return False


def on_display(target: WindowTarget, display: DisplayGeometry) -> bool:
    """Use the monitor with the largest window intersection, in physical desktop pixels."""
    try:
        import win32api
        import win32gui as gui

        ensure_dpi_awareness()
        if not _available(gui, target):
            return False
        monitor = win32api.MonitorFromWindow(target.hwnd, 0)  # MONITOR_DEFAULTTONULL
        if not monitor:
            return False
        x, y, right, bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
        return (x, y, right - x, bottom - y) == (display.x, display.y, display.width_pt, display.height_pt)
    except Exception:
        return False


def focus_display(target: WindowTarget, display_index: int) -> DisplayGeometry:
    """Use the selected window's monitor for Auto, never override an explicit choice."""
    from .capture.displays import list_displays, pick_display

    if not activate(target):
        raise ValueError("Cannot focus the selected window. Reopen it and select it again.")
    displays = [pick_display(display_index)] if display_index else list_displays()
    for display in displays:
        if on_display(target, display) and matches(target):
            return display
    raise ValueError("The selected window is not on this display. Check the window and display selection.")


def target_rects(target: WindowTarget) -> list[tuple[int, int, int, int]]:
    """Return physical desktop rects (x, y, w, h) for `target` and its visible owned dialogs.

    Fails closed ([]) if the window is unavailable, minimized, or cannot be queried.
    """
    try:
        import win32gui as gui
    except ImportError:
        return []
    try:
        if not _available(gui, target) or gui.IsIconic(target.hwnd) or _cloaked(target.hwnd):
            return []
        rects: list[tuple[int, int, int, int]] = []

        def add_rect(hwnd: int) -> None:
            left, top, right, bottom = gui.GetWindowRect(hwnd)
            if right > left and bottom > top:
                rects.append((int(left), int(top), int(right - left), int(bottom - top)))

        add_rect(target.hwnd)

        def visit(hwnd: int, _data) -> bool:
            try:
                if hwnd == target.hwnd:
                    return True
                if not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd) or _cloaked(hwnd):
                    return True
                if _pid(hwnd) != target.pid:
                    return True
                # Include owned popups/dialogs belonging to the selected window.
                if gui.GetAncestor(hwnd, 3) == target.hwnd:
                    add_rect(hwnd)
            except Exception:
                pass
            return True

        try:
            gui.EnumWindows(visit, None)
        except Exception:
            pass
        return rects
    except Exception:
        return []
