"""Exercise the packaged Tk client with an offline task and a synthetic screen."""

import os
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def invoke(app, button, status):
    button.invoke()
    assert app.stop is not None
    deadline = time.monotonic() + 30
    while app.stop is not None and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.02)
    log = app.log.get("1.0", "end")
    print(log)
    assert app.stop is None and app.status.get() == status, app.status.get()
    return log


def connections(app, network):
    import httpx

    def select(box, label):
        box.current(box["values"].index(label))
        box.event_generate("<<ComboboxSelected>>")
        app.root.update()

    select(app.choices, "OpenRouter")
    assert app.check.winfo_ismapped() and not app.address.winfo_ismapped()
    app.key_box.insert(0, "test-router")
    model = {"id": "test/vision", "architecture": {
        "input_modalities": ["text", "image"], "output_modalities": ["text"]}}
    network.side_effect = [
        httpx.Response(200, json={"data": {}}),
        httpx.Response(200, json={"data": [model, {"id": "test/text"}]}),
    ]
    log = invoke(app, app.check, "Klucz poprawny")
    assert "Klucz poprawny" in log and "test-router" not in log
    assert tuple(app.model_box["values"]) == ("test/vision",)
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

    assert "OpenRouter" in app.mic["text"]
    network.side_effect = [httpx.Response(200, json={"text": "Otwórz Notatnik"})]
    with patch("freefall.audio.mic_chunks", microphone), patch("tkinter.messagebox.askokcancel") as consent:
        consent.return_value = False
        app.mic.invoke()
        assert "OpenRouter" in consent.call_args.args[1] and network.await_count == 2
        consent.return_value = True
        invoke(app, app.mic, "Sprawdź tekst")
    assert app.task.get("1.0", "end-1c") == "Otwórz Notatnik" and not app.live.get()
    request = network.await_args.args[0]
    assert request.method == "POST" and request.url.path.endswith("/audio/transcriptions")
    assert request.headers["authorization"] == "Bearer test-router"

    select(app.deciders, "JF · TypeSafe Jev")
    assert app.jf_box.winfo_ismapped() and "TypeSafe" in app.notice["text"]
    app.jf_box.insert(0, "test-jf")
    assert app.jf_box["show"] and app.key_box.get() == "test-router"
    select(app.choices, "Własny agent")
    assert not app.check.winfo_ismapped() and not app.jf_box.winfo_ismapped()
    assert app.address.winfo_ismapped() and not app.key_box.get()
    app.address.delete(0, "end")
    app.address.insert(0, "http://agent.invalid/v1")
    with patch("tkinter.messagebox.showerror") as warning:
        app.run.invoke()
        warning.assert_called_once()
        assert "HTTPS" in warning.call_args.args[1] and app.stop is None
    assert network.await_count == 3 and "OpenAI" in app.mic["text"]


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
        patch("httpx.AsyncClient.send", side_effect=AssertionError("Network access")) as network,
    ):
        monitor.return_value.start.return_value.error = None
        root = tk.Tk()
        try:
            app = Desktop(root)
            root.update()
            assert app.model.get() == "demo" and not app.live.get()
            assert app.control.instate(["disabled"])
            log = invoke(app, app.run, "Zakończono")
            assert "Demo zakończone" in log
            assert {"mouse_down", "mouse_up", "unicode"} <= {event.kind for event in simulated.posted}
            network.assert_not_called()
            connections(app, network)
            live.assert_not_called()
            monitor.return_value.start.return_value.stop.assert_called_once()
        finally:
            root.destroy()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, USERPROFILE=home, HOME=home):
        demo()
