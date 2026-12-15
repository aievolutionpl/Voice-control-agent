"""Exercise the packaged Tk client with an offline task and a synthetic screen."""

import asyncio
import os
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def invoke(app, start, status):
    start()
    assert app.stop is not None
    deadline = time.monotonic() + 30
    while app.stop is not None and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.02)
    log = app.log.get("1.0", "end")
    print(log)
    assert app.stop is None and app.status.get() == status, app.status.get()
    return log


def wait_for(app, condition):
    deadline = time.monotonic() + 6
    while not condition() and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.015)
    assert condition(), app.log.get("1.0", "end")
    app.root.update()


def setup_walkthrough(app):
    assert app.page == "Start"
    text = invoke(app, app.guide_action.invoke, "Previewed")
    assert "No keys were sent" in text
    app.guide_next.invoke()
    assert app.guide_step == 1
    with patch("freefall.audio.check.check_microphone", return_value="Microphone ready. Test.") as check:
        invoke(app, app.guide_action.invoke, "Mic ready")
        check.assert_awaited_once()
    app.guide_next.invoke()
    app.guide_action.invoke()
    assert app.page == "Talk" and app.voice_mode.get() == "GPT-Live"
    app.show("Task")


def voice_handoff(app):
    from freefall.audio import gpt_live

    async def voice(cfg, stop, emit, **kw):
        assert kw["model"] == "gpt-live-1.1" and kw["voice"] == "gleam"
        emit("state", "Listening")
        emit("new_turn", "")
        emit("user", "Open File Explorer")
        emit("level", "62")
        emit("caption", "Review the shortcut.")
        emit("proposal", "Open File Explorer")
        while not stop.stopped:
            await asyncio.sleep(0.01)

    app.show("Talk")
    app.voice_key.set("test-voice")
    with (
        patch.object(gpt_live, "converse", voice),
        patch("tkinter.messagebox.askokcancel", return_value=True),
        patch("tkinter.messagebox.askyesno", return_value=False) as decline,
        patch("freefall.call_controls.send_shortcut", side_effect=AssertionError("No approval")) as action,
        patch("freefall.call_controls.capture_once", side_effect=AssertionError("No request")) as capture,
    ):
        app.call.invoke()
        wait_for(app, lambda: app.send_key.winfo_ismapped())
        assert app.level == 62 and app.last_proposal == "Open File Explorer"
        app.mute.invoke()
        assert app.muted.is_set()
        app.toggle_mini()
        app.mini_key.invoke()
        decline.assert_called_once()
        action.assert_not_called()
        capture.assert_not_called()
        app.toggle_mini()
        # Simulate a reviewed shortcut during a call. Preview is isolated
        # from the normal Task tab and must not close the microphone.
        call = app.job
        app.work.invoke()
        panel = app.calls.review
        assert panel is not None
        body = panel.winfo_children()[0]
        editor = next(w for w in body.winfo_children() if isinstance(w, tk.Text))
        app.output.events.put(("user", "A different request"))
        wait_for(app, lambda: app.last_phrase == "A different request")
        assert editor.get("1.0", "end-1c") == "Open File Explorer"
        preview = next(b for w in body.winfo_children() for b in w.winfo_children()
                       if isinstance(b, ttk.Button) and b["text"] == "Preview")
        preview.invoke()
        wait_for(app, lambda: app.calls.active is None)
        assert app.job is call and call.results.get_nowait() == "Preview ready. No input sent."
        assert app.muted.is_set() and not app.stop.stopped
        app.draft.invoke()
        wait_for(app, lambda: app.stop is None)
        assert app.page == "Task" and app.text() == "Open File Explorer" and not app.live.get()
        assert "test-voice" not in app.log.get("1.0", "end")
    for mode in ("OpenAI Realtime", "Selected model", "GPT-Live"):
        app.voice_mode.set(mode)
        app.refresh()
        app.root.update()
        assert bool(app.rt_row.winfo_manager()) == (mode == "OpenAI Realtime")


def connections(app, network):
    import httpx

    def select(box, label):
        box.current(box["values"].index(label))
        box.event_generate("<<ComboboxSelected>>")
        app.root.update()

    app.show("Models")
    select(app.provider_choice, "OpenRouter")
    select(app.profiles, "Astra")
    assert app.model.get() == "openai/gpt-6.3-astra"
    select(app.profiles, "Auto")
    assert app.check.winfo_ismapped() and not app.address.winfo_ismapped()
    app.key_box.insert(0, "test-router")
    model = {"id": "test/vision", "architecture": {
        "input_modalities": ["text", "image"], "output_modalities": ["text"]}}
    network.side_effect = [
        httpx.Response(200, json={"data": {}}),
        httpx.Response(200, json={"data": [model, {"id": "test/text"}]}),
    ]
    log = invoke(app, app.check.invoke, "Key valid")
    assert "Key valid." in log and "test-router" not in log
    assert tuple(app.model_box["values"]) == ("test/vision",)
    assert "Astra" not in app.profiles["values"]
    key, catalog = (call.args[0] for call in network.await_args_list)
    assert key.method == catalog.method == "GET"
    assert key.url.path.endswith("/key") and catalog.url.path.endswith("/models")
    assert key.headers["authorization"] == "Bearer test-router" and "authorization" not in catalog.headers

    async def microphone():
        # One synthetic utterance and trailing silence at 16 kHz.
        for _ in range(6):
            yield b"\x00\x22" * 480, 16000
        for _ in range(18):
            yield bytes(960), 16000

    select(app.profiles, "Custom")
    select(app.model_box, "test/vision")
    app.show("Task")
    network.side_effect = [httpx.Response(200, json={"text": "Open Notepad"})]
    with patch("freefall.audio.mic_chunks", microphone), patch("tkinter.messagebox.askokcancel") as consent:
        consent.return_value = False
        app.mic.invoke()
        assert "openrouter:elevenlabs/scribe-v2" in consent.call_args.args[1] and network.await_count == 2
        consent.return_value = True
        invoke(app, app.mic.invoke, "Review draft")
    assert app.task.get("1.0", "end-1c") == "Open Notepad" and not app.live.get()
    request = network.await_args.args[0]
    assert request.method == "POST" and request.url.path.endswith("/audio/transcriptions")
    assert request.headers["authorization"] == "Bearer test-router"

    app.show("Models")
    select(app.deciders, "TypeSafe Jev")
    assert app.jf_box.winfo_ismapped() and app.jf_box.instate(["!disabled"])
    assert "TypeSafe" in app.model_note["text"]
    app.jf_box.insert(0, "test-jf")
    assert app.jf_box["show"] and app.key_box.get() == "test-router"
    select(app.provider_choice, "Custom agent")
    assert not app.check.winfo_ismapped() and app.jf_box.instate(["disabled"])
    assert app.address.winfo_ismapped() and not app.key_box.get()
    app.address.delete(0, "end")
    app.address.insert(0, "http://agent.invalid/v1")
    app.show("Task")
    with patch("tkinter.messagebox.showerror") as warning:
        app.run.invoke()
        warning.assert_called_once()
        assert "HTTPS" in warning.call_args.args[1] and app.stop is None
    app.show("Models")
    select(app.provider_choice, "ChatGPT via Codex")
    assert app.login.winfo_ismapped() and app.account.winfo_ismapped()
    with patch("freefall.providers.codex.login_status", return_value="chatgpt") as login:
        log = invoke(app, app.account.invoke, "Connected")
        login.assert_awaited_once()
        assert "Signed in with ChatGPT" in log
    assert network.await_count == 3
    # The transcription can arrive after Realtime proposes a clearer task.
    app.output.events.put(("proposal", "Open File Explorer"))
    app.output.events.put(("user", "Could you open it?"))
    deadline = time.monotonic() + 2
    while not app.last_phrase and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.01)
    app.refresh()
    app.draft.invoke()
    assert app.text() == "Open File Explorer" and not app.live.get()
    assert app.make_job("run").kind == "shortcut"


def demo():
    # Import after selecting a disposable home for task storage and session logs.
    import mss  # noqa: F401
    import sounddevice  # noqa: F401
    from PIL import Image

    import freefall.mcp  # noqa: F401
    from freefall.act import interrupt, quartz, windows
    from freefall.capture import backends, displays
    from freefall.desktop import Desktop
    from freefall.types import DisplayGeometry

    assert Path(freefall.__file__).resolve().is_relative_to(Path(sys.executable).resolve().parent)
    screen = DisplayGeometry(1, 0, 0, 1280, 800, scale=1)
    capture = SimpleNamespace(name="synthetic", grab=lambda *_: Image.new("RGB", (1280, 800)))
    simulated = quartz.DryRunBackend()
    with (
        patch.object(displays, "list_displays", return_value=[screen]),
        patch.object(displays, "cursor_position", return_value=(10, 10)),
        patch.object(backends, "make_backend", return_value=capture),
        patch.object(interrupt, "UserInputMonitor") as monitor,
        patch.object(quartz, "DryRunBackend", return_value=simulated),
        patch.object(windows, "WindowsBackend", side_effect=AssertionError("Live input")) as live,
        patch("freefall.quick_actions.WindowsBackend", live),
        patch("freefall.quick_actions.UserInputMonitor", monitor),
        patch("httpx.AsyncClient.send", side_effect=AssertionError("Network access")) as network,
        patch("tkinter.messagebox._show", side_effect=AssertionError("Unexpected dialog")) as dialog,
    ):
        monitor.return_value.start.return_value.error = None
        root = tk.Tk()
        try:
            app = Desktop(root)
            root.update()
            setup_walkthrough(app)
            assert app.model.get() == "demo" and not app.live.get()
            assert app.control.instate(["disabled"])
            log = invoke(app, app.run.invoke, "Previewed")
            assert "Demo complete" in log
            assert {"mouse_down", "mouse_up", "unicode"} <= {event.kind for event in simulated.posted}
            app.toggle_mini()
            root.update()
            assert app.compact and app.bar.winfo_ismapped() and not app.body.winfo_ismapped()
            app.toggle_mini()
            root.update()
            assert not app.compact and app.body.winfo_ismapped() and not app.bar.winfo_ismapped()
            app.show("Shortcuts")
            app.tiles["explorer"].invoke()
            log = invoke(app, lambda: app.start("shortcut"), "Previewed")
            assert "File Explorer" in log and "No keys were sent" in log
            network.assert_not_called()
            connections(app, network)
            voice_handoff(app)
            assert network.await_count == 3
            live.assert_not_called()
            dialog.assert_not_called()
            monitor.return_value.start.return_value.stop.assert_called_once()
        finally:
            root.destroy()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, USERPROFILE=home, HOME=home):
        demo()
