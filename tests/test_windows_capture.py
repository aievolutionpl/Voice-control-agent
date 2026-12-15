"""Synthetic Win32 and MSS. Never read a real desktop, even on Windows CI."""
import ctypes
import threading
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import mss
import pytest

from freefall.act.mapping import Mapping
from freefall.capture import backends, displays, windows
from freefall.capture.backends import CaptureError, make_backend
from freefall.capture.capturer import Capturer
from freefall.clock import SessionClock


@pytest.fixture
def desktop(monkeypatch):
    for module in (backends, displays):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))

    def get_cursor(pointer):
        point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
        point.x, point.y = -4, 1
        return True

    api = Mock()
    api.GetCursorPos.side_effect = get_cursor
    monkeypatch.setattr(windows, "_user32", lambda: api)
    screens = MagicMock()
    screens.return_value.__enter__.return_value = screens.return_value
    screens.return_value.monitors = [
        dict(left=-8, top=-2, width=24, height=10),  # entire virtual desktop
        dict(left=-8, top=-2, width=8, height=4, is_primary=False),
        dict(left=0, top=0, width=16, height=8, is_primary=True),
    ]
    monkeypatch.setattr(mss, "MSS", screens)
    return api


def test_selects_physical_monitor_under_cursor_and_numbers_main_first(desktop):
    main, left = displays.list_displays()
    assert main.display_id == 1 and main.is_main
    assert left.display_id == 2 and not left.is_main
    assert left.scale == 1.0 and (left.x, left.y) == (-8, -2)
    assert displays.pick_display(1) == main
    assert displays.pick_display(2) == displays.pick_display(0) == left
    assert displays.display_at(0, 0) == main
    for bad in (-1, 3):
        with pytest.raises(ValueError, match="unavailable"):
            displays.pick_display(bad)


def test_dpi_fallback_and_failure(desktop):
    desktop.SetThreadDpiAwarenessContext.side_effect = [None, 1, None, None]
    assert displays.cursor_position() == (-4, 1)
    assert [c.args for c in desktop.SetThreadDpiAwarenessContext.call_args_list] == [(-4,), (-3,)]
    with pytest.raises(RuntimeError, match="DPI"):
        displays.list_displays()
    mss.MSS.assert_not_called()


def test_inaccessible_cursor_never_silently_switches_displays(desktop):
    desktop.GetCursorPos.side_effect = lambda _: False
    with pytest.raises(RuntimeError, match="cursor"):
        displays.pick_display()
    assert displays.pick_display(1).is_main


def test_missing_or_changed_display_does_not_redirect_capture(desktop):
    mss.MSS.return_value.monitors.pop(1)
    with pytest.raises(RuntimeError, match="outside"):
        displays.pick_display()
    mss.MSS.return_value.monitors.pop()
    with pytest.raises(RuntimeError, match="no active display"):
        displays.pick_display()


@pytest.mark.parametrize("prefer", ["auto", "mss"])
def test_app_exclusion_never_falls_back_to_unfiltered_capture(desktop, prefer):
    with pytest.raises(CaptureError, match="exclude-app"):
        make_backend(prefer, ["com.example.private"])
    mss.MSS.assert_not_called()


def test_sck_not_available(desktop):
    with pytest.raises(CaptureError, match="macOS"):
        make_backend("sck")


def test_capture_worker_uses_and_releases_its_own_dpi_aware_context(desktop):
    display = displays.pick_display()
    threads = []

    def record(*args):
        threads.append(threading.current_thread())
        return True

    desktop.SetThreadDpiAwarenessContext.side_effect = record
    screen = Mock()
    screen.grab.return_value = SimpleNamespace(size=(8, 4), bgra=bytes([0, 0, 255, 0]) * 32)
    screen.close.side_effect = record
    mss.MSS.side_effect = lambda: record() and screen
    backend = make_backend()
    assert backend.name == "mss"
    ready = threading.Event()
    capturer = Capturer(backend, display, SessionClock(), max_edge=4, on_frame=lambda _: ready.set())
    capturer.start()
    try:
        assert ready.wait(2), capturer.last_error
    finally:
        capturer.stop()

    assert len(threads) == 3 and len(set(threads)) == 1
    assert threads[0] != threading.current_thread()
    screen.grab.assert_called_with(dict(left=-8, top=-2, width=8, height=4))
    frame = capturer.ring.newest()
    assert (frame.width, frame.height) == (4, 2)
    mapping = Mapping.for_frame(frame)
    assert mapping.to_global(0, 0) == (-7, -1)
    assert mapping.to_global(3, 1) == (-1, 1)
