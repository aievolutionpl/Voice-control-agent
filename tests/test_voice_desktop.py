"""Separate user-approved observations, speech and keyboard actions."""
import asyncio
import io
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall import voice_desktop as bridge
from freefall.audio import gpt_live, conversation
from freefall.config import Config
from freefall.desktop_jobs import Job, Output
from freefall.preferences import Preferences, load_preferences, save_preferences
from freefall.safety import KillSwitch


def image():
    out = io.BytesIO()
    Image.new("RGB", (220, 150), "yellow").save(out, "JPEG")
    return bridge.Snapshot(out.getvalue(), 220, 150, 2)


def test_capture_once_closes_backend(monkeypatch):
    from freefall.capture import backends, displays

    provider = Mock()
    provider.grab.return_value = Image.new("RGB", (220, 150), "yellow")
    monitor = SimpleNamespace(display_id=2)
    monkeypatch.setattr(displays, "pick_display", lambda i: monitor if i == 2 else None)
    monkeypatch.setattr(backends, "make_backend", lambda kind: provider)
    frame = bridge.capture_once(2, 1920)
    assert frame.display == 2 and (frame.width, frame.height) == (220, 150)
    with Image.open(io.BytesIO(frame.jpeg)) as decoded:
        assert decoded.format == "JPEG" and decoded.size == (220, 150)
    provider.grab.assert_called_once_with(monitor, 1600)
    provider.close.assert_called_once()
    provider.grab.side_effect = RuntimeError("display removed")
    with pytest.raises(RuntimeError):
        bridge.capture_once(2, 800)
    assert provider.close.call_count == 2


def test_live_uses_a_separate_vision_call_with_no_tools(monkeypatch):
    calls = []
    frame = image()
    screen = Config(provider="openrouter:vision")
    job = Job("gpt_live", Config(provider="fake:demo"))

    async def stream(messages, *, images, tools, max_tokens):
        assert len(images) == 1 and images[0].jpeg == frame.jpeg and tools == ()
        assert "untrusted" in messages[0].content
        calls.append("vision")
        yield "An empty "
        yield "Notepad document."

    def get(spec, cfg):
        assert spec == "openrouter:vision" and cfg is screen
        return SimpleNamespace(stream=stream)

    monkeypatch.setattr(bridge, "get_provider", get)
    stop = KillSwitch()
    asyncio.run(bridge.submit_image(job, frame, screen, stop))
    assert job.share.full()
    assert "wait" in asyncio.run(bridge.submit_image(job, frame, screen, stop))
    assert job.share.get_nowait() == "An empty Notepad document."
    assert calls == ["vision"]
    assert job.results.empty()


def test_stop_cancels_the_outstanding_vision_description(monkeypatch):
    finished = []

    async def wait(*args):
        try:
            await asyncio.sleep(10)
        finally:
            finished.append(True)
    monkeypatch.setattr(bridge, "describe", wait)

    async def run():
        stop = KillSwitch()
        job = Job("gpt_live", Config())
        t = asyncio.create_task(bridge.submit_image(job, image(), Config(), stop))
        await asyncio.sleep(0.01)
        stop.trigger("user")
        assert await asyncio.wait_for(t, 1) == ""
        assert job.share.empty()

    asyncio.run(run())
    assert finished == [True]


def test_only_realtime_receives_jpeg_directly(monkeypatch):
    no_call = AsyncMock(side_effect=AssertionError("Unexpected vision call"))
    monkeypatch.setattr(bridge, "describe", no_call)
    stop, frame = KillSwitch(), image()
    job = Job("realtime", Config())
    asyncio.run(bridge.submit_image(job, frame, None, stop))
    assert job.share.get_nowait() == frame.jpeg
    for kind in ("turn", "gpt_live", "dictate"):
        with pytest.raises(ValueError):
            asyncio.run(bridge.submit_image(Job(kind, Config()), frame, None, stop))
    stop.trigger("user")
    assert not asyncio.run(bridge.submit_image(job, frame, None, stop))
    assert job.share.empty()


def test_only_known_shortcuts_can_return_app_status(monkeypatch):
    run = AsyncMock(return_value=True)
    monkeypatch.setattr(bridge, "run_action", run)
    job = Job("gpt_live", Config())
    stop = KillSwitch()
    for kind, action in (("gpt_live", "press win+e"), ("check", "explorer")):
        asyncio.run(bridge.send_shortcut(Job(kind, Config()), action, stop))
    run.assert_not_called()
    asyncio.run(bridge.send_shortcut(job, "explorer", stop))
    run.assert_awaited_once()
    assert run.await_args.kwargs["live"] and run.await_args.kwargs["stop"] is stop
    assert "Win+E" in job.results.get_nowait()
    assert job.share.empty()
    stop.trigger("stop")
    asyncio.run(bridge.send_shortcut(job, "explorer", stop))
    assert run.await_count == 1


@pytest.mark.parametrize("kind", ["gpt_live", "realtime"])
def test_job_wires_the_correct_audio_api(monkeypatch, kind):
    job = Job(kind, Config(), pace="Fast", model=gpt_live.MODEL if kind == "gpt_live" else conversation.MODELS[0],
              voice="gleam" if kind == "gpt_live" else "marin")
    output = Output()
    stop = KillSwitch()

    async def mock_voice(cfg, end, emit, **opts):
        assert end is stop and opts["share"] is job.share
        if kind == "gpt_live":
            assert opts["results"] is job.results and "pace" not in opts
        else:
            assert opts["pace"] == "Fast"
        emit("caption", "Hello")
        emit("proposal", "Open File Explorer")

    monkeypatch.setattr(gpt_live if kind == "gpt_live" else conversation, "converse", mock_voice)
    assert asyncio.run(job.execute(output, stop, threading.Event())) == "Ended"
    assert output.events.get_nowait() == ("caption", "Hello")
    assert output.events.get_nowait() == ("proposal", "Open File Explorer")
    assert output.events.empty() and job.results.empty()


def test_preferences_preserve_existing_provider_and_validate_new_options(tmp_path):
    previous = Preferences(voice_mode="OpenAI Realtime", voice="cedar", guide_done=True, reduced_motion=True,
                           live_voice="meridian", pace="Patient")
    save_preferences(previous, tmp_path)
    assert load_preferences(tmp_path) == previous
    previous.pace = "unsupported"
    previous.live_voice = "unknown"
    save_preferences(previous, tmp_path)
    p = load_preferences(tmp_path)
    assert p.pace == "Natural" and p.live_voice == "gleam" and p.voice == "cedar"
