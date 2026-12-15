"""Verify the Win32 ABI and event stream without posting any real input."""
import asyncio
import ctypes as C
import sys

import pytest

from freefall.act import windows
from freefall.act.events import HeldState, OSEvent, plan_events
from freefall.act.executor import Executor
from freefall.act.mapping import Mapping
from freefall.act.quartz import OUR_TAG
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.types import Frame


class User32:
    def __init__(self):
        self.sent = []
        self.results = []
        self.punctuation = 0xBF
        self.pointer = (0, 0)
        self.clip = False
        self.window = 37

    def SendInput(self, count, ptr, size):
        assert size == (40 if C.sizeof(C.c_void_p) == 8 else 28)
        n = self.results.pop(0) if self.results else count
        inputs = C.cast(ptr, C.POINTER(windows._Input))
        for i in range(n):
            event = windows._Input.from_buffer_copy(inputs[i])
            assert (event.ki if event.type == 1 else event.mi).dwExtraInfo == OUR_TAG
            if not self.clip and event.type == 0 and event.mi.dwFlags == 0xC001:
                self.pointer = (event.mi.dx * 4480 // 65536 - 1920, event.mi.dy * 1560 // 65536 - 120)
            self.sent.append(event)
        return n

    def GetSystemMetrics(self, index):
        return {76: -1920, 77: -120, 78: 4480, 79: 1560}[index]

    def GetForegroundWindow(self):
        return self.window

    def GetCursorPos(self, point):
        point._obj.x, point._obj.y = self.pointer
        return True

    def GetAsyncKeyState(self, key):
        return 0

    def GetWindowThreadProcessId(self, window, pid):
        assert window == 37
        return 81

    def GetKeyboardLayout(self, thread):
        assert thread == 81
        return 5

    def VkKeyScanExW(self, key, layout):
        assert (key, layout) == ("/", 5)
        return self.punctuation


@pytest.fixture
def backend(monkeypatch):
    monkeypatch.setattr(windows, "_user32", User32)
    return windows.WindowsBackend()


def post(backend, line):
    mapping = Mapping(960, 540, -1920, -120, 1920, 1080)
    for event in plan_events(parse_line(line), mapping, HeldState(), windows=True):
        backend.post(event)


@pytest.mark.skipif(sys.platform != "win32", reason="bind real Windows API only on Windows")
def test_native_bindings_load_without_sending_input():
    assert windows.WindowsBackend().user.SendInput


def test_native_backend_cannot_be_used_accidentally_in_dry_run(backend):
    with pytest.raises(ValueError, match="live=True"):
        Executor(backend, SessionClock())
    assert not backend.user.sent


def test_absolute_pixels_round_trip_to_the_requested_monitor():
    for size in (1920, 4480, 65535, 65536):
        for pixel in (0, 1, size // 2, size - 2, size - 1):
            absolute = windows._absolute(pixel - 1920 + 0.5, -1920, size)
            assert absolute * size // 65536 == pixel


def test_mouse_coordinates_and_clicks(backend):
    post(backend, "click 100 200 right x2")
    assert [i.type for i in backend.user.sent] == [0] * 5
    motion, *buttons = [i.mi for i in backend.user.sent]
    assert motion.dwFlags == 0xC001  # ABSOLUTE | VIRTUALDESK | MOVE
    assert (motion.dx * 4480 // 65536, motion.dy * 1560 // 65536) == (201, 401)
    assert [b.dwFlags for b in buttons] == [0x08, 0x10, 0x08, 0x10]
    with pytest.raises(ValueError):
        backend.post(OSEvent("mouse_drag", -1920.1, 0))
    assert len(backend.user.sent) == 5


def test_scroll_direction_and_range(backend):
    post(backend, "scroll 1 1 40 80")
    vertical, horizontal = [i.mi for i in backend.user.sent[1:]]
    assert (vertical.dwFlags, C.c_int32(vertical.mouseData).value) == (0x0800, -240)
    assert (horizontal.dwFlags, horizontal.mouseData) == (0x1000, 120)
    with pytest.raises(ValueError):
        backend.post(OSEvent("scroll", dy=400))


@pytest.mark.parametrize("line", ["click 0 0", "scroll 1 1 40 80", "drag 1 1 50 50"])
def test_clipped_cursor_prevents_button_or_wheel_input(backend, line):
    backend.user.clip = True
    with pytest.raises(OSError, match="screen position"):
        post(backend, line)
    assert [i.mi.dwFlags for i in backend.user.sent] == [0xC001]


def test_shortcuts_use_virtual_keys(backend):
    post(backend, "press ctrl+shift+t")
    post(backend, "press win+left")
    post(backend, "press backspace")
    post(backend, "press del")
    assert all(i.type == 1 for i in backend.user.sent)
    assert [(i.ki.wVk, i.ki.dwFlags) for i in backend.user.sent] == [
        (0xA2, 0), (0xA0, 0), (0x54, 0), (0x54, 2), (0xA0, 2), (0xA2, 2),
        (0x5B, 1), (0x25, 1), (0x25, 3), (0x5B, 3),
        (0x08, 0), (0x08, 2), (0x2E, 1), (0x2E, 3),
    ]


def test_shortcut_keeps_original_layout_until_key_up(backend):
    post(backend, "hold /")
    backend.user.punctuation = 0x131  # now requires Shift
    backend.post(OSEvent("key_up", key="/"))
    assert [i.ki.wVk for i in backend.user.sent] == [0xBF, 0xBF]
    with pytest.raises(ValueError, match="modifiers"):
        post(backend, "hold /")


def test_unicode_pairs_and_partial_release(backend):
    post(backend, 'type "ą🌍"')
    expected = [(unit, flag) for unit in (0x105, 0xD83C, 0xDF0D) for flag in (4, 6)]
    assert [(i.ki.wScan, i.ki.dwFlags) for i in backend.user.sent] == expected
    backend.user.results = [1]
    with pytest.raises(OSError, match="SendInput"):
        post(backend, 'type "abc"')
    assert [(i.ki.wScan, i.ki.dwFlags) for i in backend.user.sent[6:]] == [(97, 4), (97, 6)]


def test_type_uses_real_return_and_tab_with_unicode(backend):
    executor = Executor(backend, SessionClock(), live=True)
    cmd = parse_line(r'type "ą\n\tB"')
    result = asyncio.run(executor.execute(cmd, None))
    assert [(i.ki.wVk, i.ki.wScan, i.ki.dwFlags) for i in backend.user.sent] == [
        (0, 0x105, 4), (0, 0x105, 6), (0x0D, 0, 0), (0x0D, 0, 2),
        (0x09, 0, 0), (0x09, 0, 2), (0, 66, 4), (0, 66, 6),
    ]
    assert result.injected and not executor.held.keys
    cmd.args["text"] = "x" * 19 + "\r\n" + "y" * 21
    events = plan_events(cmd, None, HeldState(), windows=True)
    assert [e.text for e in events] == ["x" * 19, None, None, "y" * 20, "y"]
    assert [e.key for e in events if e.kind == "key_down"] == ["return"]


def test_type_stops_before_text_can_reach_another_window(backend, monkeypatch):
    executor = Executor(backend, SessionClock(), live=True)
    send = backend.post

    def post_and_switch(event):
        send(event)
        if event.kind == "key_down":
            backend.user.window = 38

    monkeypatch.setattr(backend, "post", post_and_switch)
    result = asyncio.run(executor.execute(parse_line(r'type "a\nprivate"'), None))
    assert executor.killswitch.stopped and not result.injected and not executor.held.keys
    assert [(i.ki.wVk, i.ki.dwFlags) for i in backend.user.sent] == [(0, 4), (0, 6), (13, 0), (13, 2)]


def test_failed_chord_releases_only_successful_keydowns(backend):
    executor = Executor(backend, SessionClock(), live=True)
    backend.user.results = [1, 0]
    with pytest.raises(OSError, match="SendInput"):
        asyncio.run(executor.execute(parse_line("press alt+tab"), None))
    assert [(i.ki.wVk, i.ki.dwFlags) for i in backend.user.sent] == [(0xA4, 0), (0xA4, 2)]
    assert not backend.down_codes and not executor.held.keys


def test_existing_modifier_is_never_used_or_released(backend, monkeypatch):
    monkeypatch.setattr(backend.user, "GetAsyncKeyState", lambda vk: -32768 if vk == 0x11 else 0)
    executor = Executor(backend, SessionClock(), live=True)
    with pytest.raises(OSError, match="release Shift"):
        asyncio.run(executor.execute(parse_line("press v"), None))
    assert not backend.user.sent and not executor.held.keys


def test_failed_release_stays_tracked_for_cleanup_retry(backend):
    executor = Executor(backend, SessionClock(), live=True)
    backend.user.results = [1, 0, 0]
    with pytest.raises(OSError, match="SendInput"):
        asyncio.run(executor.execute(parse_line("press ctrl+c"), None))
    assert executor.killswitch.stopped and executor.held.keys == ["control"]
    assert [ev.key for ev in executor.release_all()] == ["control"]
    assert not backend.down_codes and not executor.held.keys


def test_drag_and_stop_release_the_original_button(backend):
    executor = Executor(backend, SessionClock(), live=True)
    frame = Frame(b"", 100, 100, 0.0)
    asyncio.run(executor.execute(parse_line("hold mouse middle"), frame))
    asyncio.run(executor.execute(parse_line("move 42 21"), frame))
    assert asyncio.run(executor.execute(parse_line("click 0 0"), frame)).error
    executor.release_all()
    assert [i.mi.dwFlags for i in backend.user.sent] == [0x20, 0xC001, 0x40]
