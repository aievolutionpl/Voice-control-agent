"""Use physical desktop pixels for both MSS and Win32 input, even at mixed DPI."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import cache

from ..types import DisplayGeometry

_PER_MONITOR_AWARE_V2 = -4
_PER_MONITOR_AWARE = -3


@cache
def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
    user32.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    return user32


def ensure_dpi_awareness() -> None:
    """Set per-monitor awareness on the calling thread, including capture workers."""
    set_context = _user32().SetThreadDpiAwarenessContext
    if not (set_context(_PER_MONITOR_AWARE_V2) or set_context(_PER_MONITOR_AWARE)):
        raise RuntimeError("Cannot use per-monitor DPI coordinates on this desktop")


def list_displays() -> list[DisplayGeometry]:
    ensure_dpi_awareness()
    try:
        from mss import MSS

        with MSS() as screen:
            # Index 0 is the bounding box of the entire desktop, never a capture target.
            monitors = screen.monitors[1:]
        monitors.sort(key=lambda m: (not m["is_primary"], m["left"], m["top"]))
        return [
            DisplayGeometry(
                display_id=i,
                x=m["left"],
                y=m["top"],
                width_pt=m["width"],
                height_pt=m["height"],
                scale=1.0,
                is_main=m["is_primary"],
            )
            for i, m in enumerate(monitors, 1)
        ]
    except ImportError:
        from .displays_win import list_displays as win_displays

        return win_displays()


def cursor_position() -> tuple[float, float]:
    ensure_dpi_awareness()
    point = wintypes.POINT()
    if not _user32().GetCursorPos(ctypes.byref(point)):
        raise RuntimeError("Cannot read cursor position on this desktop")
    return float(point.x), float(point.y)
