"""Synthetic Win32 and MSS. Never read a real desktop, even on Windows CI."""
import asyncio
import ctypes
import threading
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import mss
import pytest
from PIL import Image, ImageDraw, ImageFont

from freefall.act.mapping import Mapping
from freefall.capture import FrameRing, backends, capturer, displays, windows
from freefall.capture.backends import CaptureError, make_backend
from freefall.capture.capturer import Capturer
from freefall.clock import SessionClock
from freefall.types import Frame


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
    screen.grab.return_value = mss.ScreenShot.from_size(bytearray([0, 0, 255, 0]) * 32, 8, 4)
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


def test_resize_cache_requires_identical_fresh_pixels_and_size(desktop, monkeypatch):
    display = displays.pick_display()
    resize = Mock(wraps=backends.downscale)
    monkeypatch.setattr(backends, "downscale", resize)
    screen = mss.MSS.return_value
    pixels = bytearray([0, 0, 255, 0]) * 32
    screen.grab.side_effect = lambda region: mss.ScreenShot(pixels.copy(), region)
    backend = make_backend()
    first = backend.grab(display, 4)
    first.putpixel((0, 0), (0, 0, 0))
    assert backend.grab(display, 4).getpixel((0, 0)) == (255, 0, 0)
    assert resize.call_count == 1 and screen.grab.call_count == 2
    pixels[-2] = 0  # one changed byte in the last pixel
    assert backend.grab(display, 4).getpixel((3, 1))[0] < 255
    assert backend.grab(display, 2).size == (2, 1)
    assert resize.call_count == 3
    screen.grab.side_effect = RuntimeError("no desktop")
    with pytest.raises(RuntimeError, match="no desktop"):
        backend.grab(display, 2)
    assert backend._local.scaled is None
    backend.close()


def test_repeated_screen_still_updates_verification_and_heartbeat(desktop):
    display = displays.pick_display()
    screen = mss.MSS.return_value
    screen.grab.side_effect = lambda region: mss.ScreenShot(bytearray(8 * 4 * 4), region)
    clock = Mock()
    clock.now.side_effect = [0, 0.5, 2]
    capture = Capturer(make_backend(), display, clock, max_edge=4)
    first = capture.capture_once()
    assert first.changed and capture.capture_once() is None
    assert first.meta["verified_t"] == 0.5
    heartbeat = capture.capture_once()
    assert not heartbeat.changed and heartbeat.jpeg == first.jpeg
    assert screen.grab.call_count == 3
    capture.backend.close()
    assert capture.backend._local.scaled is None


def test_ring_notifies_all_matching_readers_and_removes_cancelled_waits():
    async def run():
        ring = FrameRing()
        readers = [asyncio.create_task(ring.wait_change_after(1, 1)) for _ in range(3)]
        await asyncio.sleep(0)
        assert ring.capture_requested.is_set()
        assert not ring.awaiting_reaction(1)
        assert ring.awaiting_reaction(2)
        readers.pop().cancel()
        ring.push(Frame(b"x", 1, 1, 2, changed=False))
        await asyncio.sleep(0)
        assert not any(task.done() for task in readers)
        worker = threading.Thread(target=ring.push, args=(Frame(b"y", 1, 1, 3),))
        worker.start()
        worker.join()
        assert all(frame.t == 3 for frame in await asyncio.gather(*readers))
        assert not ring.awaiting_reaction(4)
        ring.capture_requested.clear()
        assert await ring.wait_change_after(1, 1)
        assert not ring.capture_requested.is_set()  # a matching frame is already present
        assert await ring.wait_change_after(3, 0.01) is None
        assert not ring._waiters

    asyncio.run(run())


@pytest.mark.parametrize("size", [(768, 432), (1280, 720), (1920, 1080)])
@pytest.mark.parametrize("edit", ["type", "checkbox"])
def test_live_edit_wakes_planner_before_heartbeat(size, edit):
    async def run():
        # Virtual session clock. No real desktop or wall-clock latency threshold.
        img = Image.new("RGB", size, "white")
        clock = Mock()
        clock.now.side_effect = [0, 0.25, 0.5, 0.51, 0.54, 0.60, 0.75]
        capture = Capturer(SimpleNamespace(grab=lambda *_: img, name="mss"), None,
                           clock, boost_after_action=True)
        first = capture.capture_once()
        draw = ImageDraw.Draw(img)
        # A prior small update must not be mistaken for a later action.
        draw.rectangle((20, 20, 36, 36), fill="black")
        assert capture.capture_once() is None
        reader = asyncio.create_task(capture.ring.wait_change_after(0.5, 1.5))
        await asyncio.sleep(0)
        assert capture.capture_once() is None  # same instant as dispatch
        assert capture.capture_once() is None  # still unchanged
        draw.line((300, 200, 300, 219), width=2, fill="black")
        assert capture.capture_once() is None  # caret only
        assert first.meta["verified_t"] == 0.54
        if edit == "type":
            draw.text((320, 200), "Hello", font=ImageFont.load_default(size=16), fill="black")
        else:
            draw.rectangle((320, 200, 332, 212), fill="#0066ff")
        reaction = capture.capture_once()
        assert reaction is not None and reaction.changed and reaction.diff < capture.gate.threshold
        assert reaction.t == 0.60 and reaction.jpeg != first.jpeg
        assert await reader is reaction
        assert not capture.ring.awaiting_reaction(0.75)
        draw.rectangle((350, 200, 362, 212), fill="#0066ff")
        assert capture.capture_once() is None  # normal gate restored

    asyncio.run(run())


def test_small_edit_detection_requires_enabled_boost_and_a_live_waiter():
    async def run():
        img = Image.new("RGB", (1280, 720), "white")
        clock = Mock()
        clock.now.side_effect = [0, 0.1, 0.2]
        capture = Capturer(SimpleNamespace(grab=lambda *_: img, name="mss"), None, clock)
        capture.capture_once()
        reader = asyncio.create_task(capture.ring.wait_change_after(0, 1))
        await asyncio.sleep(0)
        assert capture.ring.awaiting_reaction(0.1)
        draw = ImageDraw.Draw(img)
        draw.rectangle((200, 200, 212, 212), fill="black")
        assert capture.capture_once() is None  # no boost configured
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
        assert not capture.ring.awaiting_reaction(0.2)
        capture.boost_after_action = True
        draw.rectangle((230, 200, 242, 212), fill="black")
        assert capture.capture_once() is None

    asyncio.run(run())


@pytest.mark.parametrize("boost, fps, expected", [
    (False, 4, [0, 0.25]),
    (True, 4, [0, 1 / 12, 0.25, 0.25 + 1 / 12]),
    (True, 8, [0, 0.125, 0.25, 0.375]),
])
def test_boost_is_bounded_and_preserves_periodic_samples(monkeypatch, boost, fps, expected):
    # Simulate continuous demand on a virtual clock for half a second.
    now = 0
    times = []
    capture = Capturer(None, None, SessionClock(), fps=fps, boost_after_action=boost)

    def wait(seconds):
        nonlocal now
        now += max(0, seconds)
        return now >= 0.5

    def grab():
        times.append(now)
        capture.ring.capture_requested.set()
        capture.ring.capture_requested.set()

    monkeypatch.setattr(capturer, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(capture, "capture_once", grab)
    monkeypatch.setattr(capture._stop, "is_set", lambda: now >= 0.5)
    monkeypatch.setattr(capture._stop, "wait", wait)
    capture._capture_loop()
    assert times == pytest.approx(expected)
