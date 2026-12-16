"""Tests for privacy window masking, custom workflows, keystore, hotkeys, routing, Brain feedback, and usage."""
from __future__ import annotations

import asyncio
import ctypes
import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from freefall import custom_profiles, hotkeys, keystore, quick_actions, routing, voice_desktop
from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.capturer import Capturer
from freefall.capture.gate import mask_to_rects
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.desktop_jobs import Output
from freefall.i18n import tr
from freefall.preferences import Preferences, load_preferences, save_preferences
from freefall.providers.fake import FakeProvider
from freefall.safety import KillSwitch, SafetyGate
from freefall.tasks import TaskStore
from freefall.types import DisplayGeometry, Frame
from freefall.usage import SessionUsage
from freefall.window_target import WindowTarget, target_rects


def test_mask_to_rects_blacks_out_other_windows_and_fails_closed():
    display = DisplayGeometry(1, 100, 50, 400, 300, 1.0, True)
    img = Image.new("RGB", (400, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((10, 10, 90, 90), fill=(255, 0, 0))  # sensitive outside window
    draw.rectangle((200, 100, 320, 220), fill=(0, 255, 0))  # target window in local coords

    # Rect in physical desktop coords: (100+200, 50+100, 120, 120)
    masked = mask_to_rects(img, display, [(300, 150, 120, 120)], pad=0)
    assert masked.size == (400, 300)
    assert masked.getpixel((50, 50)) == (0, 0, 0)
    assert masked.getpixel((250, 150)) == (0, 255, 0)

    # Empty rects or missing display must fail closed to solid black.
    assert mask_to_rects(img, display, []).getpixel((250, 150)) == (0, 0, 0)
    assert mask_to_rects(img, None, [(300, 150, 120, 120)]).getpixel((250, 150)) == (0, 0, 0)


def test_capturer_masks_before_change_gate():
    display = DisplayGeometry(1, 0, 0, 200, 100, 1.0, True)
    base = Image.new("RGB", (200, 100), "black")
    ImageDraw.Draw(base).rectangle((100, 20, 180, 80), fill="blue")

    outside_popup = base.copy()
    ImageDraw.Draw(outside_popup).rectangle((0, 0, 80, 80), fill="red")

    inside_edit = base.copy()
    ImageDraw.Draw(inside_edit).rectangle((110, 30, 170, 70), fill="yellow")

    frames = iter([base, outside_popup, inside_edit])
    backend = SimpleNamespace(name="mss", grab=lambda *_a: next(frames))
    clock = Mock()
    clock.now.side_effect = [0.0, 0.2, 0.4]
    cap = Capturer(backend, display, clock, mask_rects=lambda: [(100, 20, 80, 60)])

    f1 = cap.capture_once()
    assert f1 is not None and f1.meta.get("masked") is True
    # Change strictly outside target window must be masked out and ignored by ChangeGate.
    assert cap.capture_once() is None
    # Change inside target window triggers a kept masked frame.
    f2 = cap.capture_once()
    assert f2 is not None and f2.changed
    with Image.open(io.BytesIO(f2.jpeg)) as decoded:
        assert decoded.getpixel((20, 20))[0] < 10  # still black outside


def test_target_rects_collects_target_and_owned_dialogs_only(monkeypatch):
    target = WindowTarget(10, 100, "editor.exe", "Doc")
    rects_map = {
        10: (100, 100, 500, 400),
        11: (150, 150, 350, 300),  # owned popup of 10 in same pid
        12: (600, 100, 900, 400),  # unrelated window same pid
        13: (0, 0, 200, 200),      # different pid
    }
    pids = {10: 100, 11: 100, 12: 100, 13: 200}
    ancestors = {10: 10, 11: 10, 12: 12, 13: 13}
    minimized = set()
    gui = SimpleNamespace(
        IsWindowVisible=lambda h: h in rects_map,
        IsWindowEnabled=lambda h: True,
        IsIconic=lambda h: h in minimized,
        GetWindowRect=lambda h: rects_map[h],
        GetAncestor=lambda h, flag: ancestors[h],
        EnumWindows=lambda cb, _d: [cb(h, None) for h in (10, 11, 12, 13)],
    )
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    import freefall.window_target as wt
    monkeypatch.setattr(wt, "_pid", lambda h: pids[h])
    monkeypatch.setattr(wt, "_cloaked", lambda h: False)
    monkeypatch.setattr(wt, "os", SimpleNamespace(getpid=lambda: 999))

    assert target_rects(target) == [(100, 100, 400, 300), (150, 150, 200, 150)]
    minimized.add(10)
    assert target_rects(target) == []


def test_capture_once_applies_optional_mask(monkeypatch):
    from freefall.capture import backends, displays
    import freefall.window_target as wt

    display = DisplayGeometry(1, 0, 0, 200, 100, 1.0, True)
    img = Image.new("RGB", (200, 100), "white")
    provider = SimpleNamespace(grab=lambda *_a: img, close=lambda: None)
    monkeypatch.setattr(displays, "pick_display", lambda i: display)
    monkeypatch.setattr(backends, "make_backend", lambda kind: provider)
    monkeypatch.setattr(wt, "target_rects", lambda t: [(100, 20, 80, 60)])

    snap = voice_desktop.capture_once(1, 1280, target=WindowTarget(1, 2, "a.exe", "A"), mask=True)
    with Image.open(io.BytesIO(snap.jpeg)) as decoded:
        assert decoded.getpixel((10, 10))[0] < 10
        assert decoded.getpixel((140, 50))[0] > 240


def test_custom_profiles_round_trip_safety_and_window_action(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    custom_profiles.add_custom_workflow("Code.exe", "Explain error", "Read the Problems panel without editing.")
    custom_profiles.add_custom_shortcut("Code.exe", "ctrl+shift+p", ["Command palette", "Paleta poleceń"])

    assert custom_profiles.custom_templates_for("code.exe") == {
        "Explain error": "Read the Problems panel without editing."
    }
    target = WindowTarget(1, 2, "code.exe", "main.py")
    act = quick_actions.window_action(target, "Paleta poleceń!")
    assert act is not None and act.command == "press ctrl+shift+p"

    # Reject dangerous chords, secrets, and invalid executables.
    for bad_chord in ("alt+f4", "win+r", "ctrl+v", "del"):
        with pytest.raises(ValueError):
            custom_profiles.add_custom_shortcut("code.exe", bad_chord, ["Dangerous"])
    with pytest.raises(ValueError):
        custom_profiles.add_custom_workflow("code.exe", "Leak", "Use sk-secret1234567890")
    with pytest.raises(ValueError):
        custom_profiles.add_custom_workflow("not-an-exe", "Bad", "Do something")

    custom_profiles.remove_custom_shortcut("code.exe", "ctrl+shift+p")
    custom_profiles.remove_custom_workflow("code.exe", "Explain error")
    assert custom_profiles.load_custom_profiles() == {}


def test_keystore_win32_round_trip_and_validation(monkeypatch):
    store: dict[str, bytes] = {}

    class FakeAdvapi:
        def CredWriteW(self, cred_ptr, flags):
            cred = cred_ptr._obj
            raw = bytes(ctypes.cast(cred.CredentialBlob, ctypes.POINTER(ctypes.c_ubyte * cred.CredentialBlobSize)).contents)
            store[cred.TargetName] = raw
            return True

        def CredReadW(self, target, ctype, flags, out_ptr):
            if target not in store:
                return False
            raw = store[target]
            buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
            cred = keystore._CREDENTIALW(CredentialBlobSize=len(raw), CredentialBlob=buf)
            self._keep = (buf, cred)
            out_ptr._obj.contents = cred
            return True

        def CredDeleteW(self, target, ctype, flags):
            return store.pop(target, None) is not None

        def CredFree(self, ptr):
            pass

    monkeypatch.setattr(keystore, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(keystore, "_advapi32", lambda: FakeAdvapi())

    assert keystore.save_secret("openrouter", "or-secret-value")
    assert keystore.load_secret("openrouter") == "or-secret-value"
    assert keystore.delete_secret("openrouter")
    assert keystore.load_secret("openrouter") == ""

    with pytest.raises(ValueError):
        keystore.save_secret("unknown_vendor", "abc")
    with pytest.raises(ValueError):
        keystore.save_secret("openai", "bad\x00key")


def test_global_hotkeys_registers_dispatches_and_cleans_up(monkeypatch):
    registered = []
    unregistered = []
    messages = iter([(hotkeys.WM_HOTKEY, 1), (hotkeys.WM_HOTKEY, 2), (hotkeys.WM_QUIT, 0)])

    class FakeUser:
        def RegisterHotKey(self, hwnd, hid, mods, vk):
            registered.append(hid)
            return True

        def UnregisterHotKey(self, hwnd, hid):
            unregistered.append(hid)
            return True

        def GetMessageW(self, msg_ptr, hwnd, fmin, fmax):
            kind, wparam = next(messages, (hotkeys.WM_QUIT, 0))
            msg_ptr._obj.message = kind
            msg_ptr._obj.wParam = wparam
            return 0 if kind == hotkeys.WM_QUIT else 1

        def PostThreadMessageW(self, tid, msg, wp, lp):
            return True

    fake_kernel = SimpleNamespace(GetCurrentThreadId=lambda: 777)
    monkeypatch.setattr(hotkeys, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(hotkeys, "_win32", lambda: (FakeUser(), fake_kernel))

    seen = []
    hk = hotkeys.GlobalHotkeys(seen.append).start()
    hk.stop()
    assert seen == ["dictate", "mute"]
    assert registered == [1, 2, 3]
    assert set(unregistered) == {1, 2, 3}


def test_brain_warns_when_live_actions_produce_no_screen_change():
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 800, 600, clock.now(), display=DisplayGeometry(1, 0, 0, 800, 600, 1.0)))
    provider = FakeProvider(script=[
        "click 100 100\n",
        "click 100 100\n",
        'done "finished"\n',
    ])
    brain = Brain(
        provider=provider,
        decider=None,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, KillSwitch(), live=True),
        gate=SafetyGate(None, mode="off"),
        clock=clock,
        config=BrainConfig(dry_run=False, max_turns=3, app_response_timeout_s=0.01, verify_done=False),
        printer=lambda _m: None,
    )
    res = asyncio.run(brain.run("click button"))
    assert res.status == "done"
    ctx2 = provider.calls[1]["messages"][1].content
    ctx3 = provider.calls[2]["messages"][1].content
    assert "No screen change detected" in ctx2
    assert "Repeated the exact same actions" in ctx3


def test_app_aware_routing_and_polish_editing_verbs():
    r1 = routing.select_model("openrouter", "Review the layers panel", "Auto", app_profile="Photoshop")
    assert r1.profile == "Precision" and "Creative editor" in r1.reason
    r2 = routing.select_model("openrouter", "Scroll down", "Auto", app_profile="CapCut")
    assert r2.profile == "Fast"
    r_browser = routing.select_model("openrouter", "Summarize the visible article", "Auto", app_profile="Browser")
    assert r_browser.profile == "Balanced"
    r3 = routing.select_model("openrouter", "Przytnij początek klipu", "Auto")
    assert r3.profile == "Precision"


def test_session_usage_task_history_preferences_and_i18n(tmp_path):
    usage = SessionUsage()
    usage.record(model="gpt-6.1-terra", input_tokens=1000, output_tokens=500)
    assert "~$" in usage.summary() and "1.5k tok" in usage.summary()
    usage.record(model="openrouter:openai/gpt-6.1-terra", input_tokens=0, output_tokens=0, reported_usd=0.025)
    assert usage.summary().startswith("Session: $0.0250")

    out = Output()
    out.record_usage("gpt-6-luna", 100, 50, None)
    assert out.events.get_nowait() == ("usage", ("gpt-6-luna", 100, 50, None))

    store = TaskStore(tmp_path / "tasks.sqlite", session="s1")
    t1 = store.add("First task", activate=True)
    store.note("Checked layers", t1.id)
    store.done(t1.id)
    runs = store.recent_runs()
    assert len(runs) == 1 and runs[0]["title"] == "First task" and runs[0]["notes"] == ["Checked layers"]
    store.clear_all()
    assert store.recent_runs() == []
    store.close()

    prefs = Preferences(mask_other_windows=False, remember_keys=True, global_hotkeys=True, language="pl")
    save_preferences(prefs, tmp_path)
    assert load_preferences(tmp_path) == prefs
    assert tr("pl", "nav.Talk") == "Rozmowa"
    assert tr("en", "nav.Talk") == "Talk"
