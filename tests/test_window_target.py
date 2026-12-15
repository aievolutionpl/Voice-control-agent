"""Window selection and guarded input with synthetic Win32 windows."""
import asyncio
import sys
from types import SimpleNamespace

import pytest

from freefall import window_target as windows
from freefall.act import windows as native
from freefall.act.events import OSEvent
from freefall.act.executor import Executor
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.types import DisplayGeometry


TARGET = windows.WindowTarget(20, 200, "editor.exe", "Report")


@pytest.fixture
def gui(monkeypatch):
    # Two equal captions in one process. Only the selected HWND may receive input.
    state = SimpleNamespace(active=20, pids={20: 200, 21: 200}, minimized=set(), activated=[])
    gui = SimpleNamespace(
        GetForegroundWindow=lambda: state.active,
        IsWindowVisible=lambda hwnd: hwnd != 22,
        IsWindowEnabled=lambda hwnd: hwnd != 23,
        GetAncestor=lambda hwnd, flag: 24 if hwnd == 25 else hwnd,
        GetWindowLong=lambda hwnd, index: 0x80 if hwnd == 26 else 0,
        GetClassName=lambda hwnd: "Shell_TrayWnd" if hwnd == 27 else "Editor",
        GetWindowText=lambda hwnd: "Report",
        IsIconic=lambda hwnd: hwnd in state.minimized,
    )
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setattr(windows, "os", SimpleNamespace(getpid=lambda: 240))
    monkeypatch.setattr(windows, "_pid", lambda hwnd: state.pids[hwnd])
    monkeypatch.setattr(windows, "_cloaked", lambda hwnd: hwnd == 28)
    state.gui = gui
    return state


def test_enumerate_only_real_windows_and_distinguish_duplicate_titles(gui, monkeypatch):
    gui.pids.update({h: h * 10 for h in range(22, 30)})
    gui.minimized.add(21)
    # HWND 30 disappears during enumeration. HWND 29 has inaccessible process metadata.
    gui.gui.EnumWindows = lambda callback, data: [callback(hwnd, data) for hwnd in range(20, 31)]
    queried = []

    def executable(pid):
        queried.append(pid)
        return "editor.exe" if pid == 200 else ""

    monkeypatch.setattr(windows, "_executable", executable)
    first, second = windows.list_targets()
    assert (first, second.hwnd) == (TARGET, 21)
    assert first.label != second.label and first.exe in first.label and "Report" in first.label
    assert queried == [200, 290]


def test_window_label_has_no_line_breaks_or_direction_override():
    label = windows.WindowTarget(10, 77, "app.exe", "Notes\n\u202e" + "x" * 200).label
    assert "Notes" in label and "\n" not in label and "\u202e" not in label and len(label) < 100


@pytest.mark.parametrize("ok", [True, False])
def test_executable_name_comes_from_process_image_and_closes_handle(monkeypatch, ok):
    closed = []

    def query(handle, flags, buffer, length):
        buffer.value = r"C:\Program Files\Editor.EXE"
        return ok

    kernel = SimpleNamespace(OpenProcess=lambda access, inherit, pid: 45, QueryFullProcessImageNameW=query,
                             CloseHandle=closed.append)
    monkeypatch.setattr(windows, "_native", lambda: (kernel, None, None))
    assert windows._executable(200) == ("editor.exe" if ok else "")
    assert closed == [45]


def test_restore_before_activation_and_verify_the_actual_foreground(gui, monkeypatch):
    gui.active = 21
    gui.minimized.add(20)

    def restore(hwnd, flag):
        assert flag == 9
        gui.minimized.remove(hwnd)

    def activate(hwnd):
        assert not gui.minimized
        gui.activated.append(hwnd)
        gui.active = hwnd

    gui.gui.SetForegroundWindow = activate
    monkeypatch.setattr(windows, "_native", lambda: (None, None, SimpleNamespace(ShowWindowAsync=restore)))
    assert not windows.matches(TARGET)
    assert windows.activate(TARGET) and windows.matches(TARGET)
    assert windows.activate(TARGET) and gui.activated == [20]
    gui.pids[20] = 999
    assert not windows.matches(TARGET) and not windows.activate(TARGET)
    assert gui.activated == [20]


def test_denied_focus_does_not_trigger_repeated_requests(gui, monkeypatch):
    gui.active = 21
    gui.gui.SetForegroundWindow = gui.activated.append
    monkeypatch.setattr(windows, "time", SimpleNamespace(monotonic=iter([1, 2]).__next__))
    assert not windows.activate(TARGET)
    assert gui.activated == [20]


def test_monitor_with_largest_overlap_uses_physical_coordinates(gui, monkeypatch):
    api = SimpleNamespace(MonitorFromWindow=lambda hwnd, flag: 7 if (hwnd, flag) == (20, 0) else None,
                          GetMonitorInfo=lambda monitor: {"Monitor": (-1920, -200, 0, 880)})
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setattr(windows, "ensure_dpi_awareness", lambda: None)
    left = DisplayGeometry(2, -1920, -200, 1920, 1080, 1)
    assert windows.on_display(TARGET, left)
    assert not windows.on_display(TARGET, DisplayGeometry(1, 0, 0, 1920, 1080, 1))
    gui.pids.clear()
    assert not windows.on_display(TARGET, left)


@pytest.fixture
def backend(gui, monkeypatch):
    gui.hits, gui.sent = [], []
    gui.root = TARGET.hwnd

    def hit(point):
        gui.hits.append((point.x, point.y))
        return 78  # child window

    def cursor(point):
        point._obj.x, point._obj.y = 16, 25
        return True

    user = SimpleNamespace(GetAsyncKeyState=lambda vk: 0, GetForegroundWindow=lambda: gui.active,
                           GetSystemMetrics=lambda index: 0 if index in (76, 77) else 1000,
                           GetCursorPos=cursor, WindowFromPoint=hit,
                           GetAncestor=lambda hwnd, flag: gui.root if (hwnd, flag) == (78, 2) else None)
    monkeypatch.setattr(native, "_user32", lambda: user)
    result = native.WindowsBackend(target=TARGET)
    monkeypatch.setattr(result, "_send", lambda *inputs: gui.sent.extend(inputs))
    return result


@pytest.mark.parametrize("kind", ["key_down", "unicode", "mouse_move", "mouse_down", "mouse_drag", "scroll"])
def test_reject_events_after_foreground_or_pid_drift(gui, backend, kind):
    event = OSEvent(kind, 16, 25, key="a", text="test", dy=1)
    gui.active = 21
    with pytest.raises(OSError, match="no longer active"):
        backend.post(event)
    gui.active = TARGET.hwnd
    gui.pids[TARGET.hwnd] += 1
    with pytest.raises(OSError, match="no longer active"):
        backend.post(event)
    assert not gui.sent


@pytest.mark.parametrize("kind", ["mouse_move", "mouse_drag", "mouse_down", "scroll"])
def test_check_pointer_destinations_including_overlays_after_move(gui, backend, kind):
    backend.post(OSEvent("mouse_move", 16.3, 25.7))
    gui.root = 21  # sibling window covers the point without taking focus
    with pytest.raises(OSError, match="covered"):
        backend.post(OSEvent(kind, 16.3, 25.7, dy=1))
    assert gui.hits == [(16, 25)] * 2 and len(gui.sent) == 1


def test_anchorless_press_checks_the_actual_pointer_and_permits_cleanup(gui, backend):
    backend.post(OSEvent("mouse_down"))
    assert gui.hits == [(16, 25)]
    gui.active = 21
    backend.post(OSEvent("mouse_up"))
    assert [event.mi.dwFlags for event in gui.sent] == [2, 4]


def test_mid_chord_focus_loss_releases_modifiers_and_stops(gui, backend, monkeypatch):
    def send(event):
        gui.sent.append(event)
        gui.active = 21

    monkeypatch.setattr(backend, "_send", send)
    executor = Executor(backend, SessionClock(), live=True)
    with pytest.raises(OSError, match="no longer active"):
        asyncio.run(executor.execute(parse_line("press ctrl+t"), None))
    assert [(event.ki.wVk, event.ki.dwFlags) for event in gui.sent] == [(0xA2, 0), (0xA2, 2)]
    assert not executor.held.keys and not backend.down_codes


@pytest.mark.parametrize("chord,blocked_key", [
    ("win+d", 0x5B), ("rightcmd+left", 0x5C), ("alt+tab", 0x09), ("rightoption+shift+tab", 0x09),
    ("alt+esc", 0x1B), ("ctrl+esc", 0x1B), ("rightcontrol+shift+esc", 0x1B),
    ("alt+f4", 0x73), ("alt+space", 0x20), ("ctrl+alt+del", 0x2E),
])
def test_locked_window_blocks_system_chords_before_the_trigger_key(gui, backend, chord, blocked_key):
    executor = Executor(backend, SessionClock(), live=True)
    with pytest.raises(OSError, match="system shortcut"):
        asyncio.run(executor.execute(parse_line(f"press {chord}"), None))
    assert all(event.ki.wVk != blocked_key for event in gui.sent)
    assert not executor.held.keys and not backend.down_codes


@pytest.mark.parametrize("chord", ["ctrl+tab", "ctrl+shift+tab", "alt+left", "ctrl+f", "esc"])
def test_locked_window_still_allows_in_app_navigation(gui, backend, chord):
    executor = Executor(backend, SessionClock(), live=True)
    result = asyncio.run(executor.execute(parse_line(f"press {chord}"), None))
    assert result.injected and gui.sent and not backend.down_codes


def test_unlocked_legacy_backend_still_accepts_global_actions(gui, backend, monkeypatch):
    unlocked = native.WindowsBackend()
    monkeypatch.setattr(unlocked, "_send", backend._send)
    executor = Executor(unlocked, SessionClock(), live=True)
    result = asyncio.run(executor.execute(parse_line("press win+d"), None))
    assert result.injected and gui.sent[0].ki.wVk == 0x5B and not unlocked.down_codes


def test_focus_display_uses_the_target_monitor_only_in_auto_mode(gui, monkeypatch):
    primary = DisplayGeometry(1, 0, 0, 1920, 1080, 1)
    left = DisplayGeometry(2, -1920, 0, 1920, 1080, 1)
    monkeypatch.setattr("freefall.capture.displays.list_displays", lambda: [primary, left])
    monkeypatch.setattr(windows, "on_display", lambda target, display: display == left)
    assert windows.focus_display(TARGET, 0) == left
    assert windows.focus_display(TARGET, 2) == left
    with pytest.raises(ValueError, match="not on this display"):
        windows.focus_display(TARGET, 1)
    gui.pids.clear()
    with pytest.raises(ValueError, match="Cannot focus"):
        windows.focus_display(TARGET, 0)
