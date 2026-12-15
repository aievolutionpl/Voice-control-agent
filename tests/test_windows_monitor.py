"""Exercise Windows hook registration, callbacks and shutdown without OS input."""
import ctypes
import sys
import threading
from types import SimpleNamespace

import pytest

from freefall.act import interrupt
from freefall.act import windows_monitor as win
from freefall.safety import KillSwitch


@pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows system DLLs")
def test_native_bindings_load_without_registering_hooks():
    user, module, proc = win._api()
    assert user and module and proc
    assert ctypes.sizeof(win._Keyboard) == (24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 20)
    assert ctypes.sizeof(win._Mouse) == (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)


class FakeUser32:
    def __init__(self):
        self.hooks = {}
        self.removed = []
        self.wake = threading.Event()
        self.fail_install = False

    def SetWindowsHookExW(self, kind, callback, module, tid):
        if self.fail_install and kind == win.WH_MOUSE_LL:
            return 0
        self.hooks[kind] = callback
        return kind

    def UnhookWindowsHookEx(self, handle):
        self.removed.append(handle)

    def MsgWaitForMultipleObjectsEx(self, count, objects, timeout, mask, flags):
        return 0xFFFFFFFF if self.wake.wait(timeout / 1000) else 0x102

    def CallNextHookEx(self, *args):
        return 42


@pytest.fixture
def api(monkeypatch):
    user = FakeUser32()
    monkeypatch.setattr(interrupt, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(win, "_api", lambda: (user, 1, lambda callback: callback))
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError("test failure"), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    return user


def test_hooks_ignore_only_own_input_and_forward_events(api):
    seen = []
    monitor = interrupt.UserInputMonitor(KillSwitch(), seen.append).start()
    try:
        assert not monitor.error
        key = api.hooks[win.WH_KEYBOARD_LL]
        mouse = api.hooks[win.WH_MOUSE_LL]
        k = win._Keyboard(vkCode=win.VK_ESCAPE, flags=win.LLKHF_INJECTED, dwExtraInfo=win.OUR_TAG)
        m = win._Mouse(flags=win.LLMHF_INJECTED, dwExtraInfo=win.OUR_TAG)
        assert key(0, 0x0100, ctypes.addressof(k)) == 42
        assert mouse(0, 0x0200, ctypes.addressof(m)) == 42
        assert key(-1, 0x0100, 0) == 42  # negative codes must not inspect lParam
        assert key(0, 0x0101, ctypes.addressof(k)) == 42  # key up
        assert seen == []
        m.dwExtraInfo = 0  # injected by another process
        for msg in (0x0200, 0x0204, 0x020E):
            assert mouse(0, msg, ctypes.addressof(m)) == 42
        k.flags = 0  # hardware events count even with coincidental extra info
        k.vkCode = 53  # '5' on Windows, Escape on macOS
        key(0, 0x0100, ctypes.addressof(k))
        k.vkCode = win.VK_ESCAPE
        key(0, 0x0104, ctypes.addressof(k))
        assert seen == ["mouse_move", "mouse_down", "scroll", "key_down", "key_down"]
        assert not monitor.killswitch.stopped
        key(0, 0x0100, ctypes.addressof(k))
        assert monitor.killswitch.stopped
    finally:
        monitor.stop()
    assert api.removed == [win.WH_MOUSE_LL, win.WH_KEYBOARD_LL]


def test_partial_registration_prevents_start_and_unhooks_keyboard(api):
    api.fail_install = True
    monitor = interrupt.UserInputMonitor(KillSwitch()).start()
    assert "test failure" in monitor.error
    assert api.removed == [win.WH_KEYBOARD_LL]


def test_lost_message_pump_stops_a_live_session(api):
    monitor = interrupt.UserInputMonitor(KillSwitch()).start()
    assert not monitor.error
    api.wake.set()
    monitor._thread.join(timeout=1)
    assert monitor.killswitch.stopped
    assert "test failure" in monitor.error
    assert api.removed == [win.WH_MOUSE_LL, win.WH_KEYBOARD_LL]


def test_callback_error_stops_agent_and_passes_through_user_input(api):
    def fail(kind):
        raise RuntimeError("interrupt callback failed")

    monitor = interrupt.UserInputMonitor(KillSwitch(), fail).start()
    try:
        mouse = api.hooks[win.WH_MOUSE_LL]
        event = win._Mouse()
        assert mouse(0, 0x0201, ctypes.addressof(event)) == 42
        assert monitor.killswitch.stopped
    finally:
        monitor.stop()


def test_only_one_stationary_synthetic_echo_after_own_release_is_ignored(api):
    seen = []
    monitor = interrupt.UserInputMonitor(KillSwitch(), seen.append).start()
    try:
        mouse = api.hooks[win.WH_MOUSE_LL]

        def send(msg, t, x=42, flags=win.LLMHF_INJECTED, tag=0):
            event = win._Mouse(x=x, y=50, flags=flags, time=t, dwExtraInfo=tag)
            assert mouse(0, msg, ctypes.addressof(event)) == 42

        send(0x0202, 100, tag=win.OUR_TAG)
        send(0x0200, 105)
        assert not seen
        send(0x0200, 106)
        assert seen == ["mouse_move"]
        for kwargs in ({"x": 43}, {"flags": 0}, {"tag": 123}, {"t": 151}):
            seen.clear()
            send(0x0202, 100, tag=win.OUR_TAG)
            send(0x0200, **{"t": 105, **kwargs})
            assert seen == ["mouse_move"]
        seen.clear()
        send(0x0202, 200)  # foreign release
        send(0x0200, 201)
        send(0x0202, 202, tag=win.OUR_TAG)
        send(0x0201, 203)
        send(0x0200, 204)
        assert seen == ["mouse_move", "mouse_down", "mouse_move"]
    finally:
        monitor.stop()
