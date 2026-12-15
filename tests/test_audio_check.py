"""The onboarding check uses a synthetic default input and no audio hardware."""
import asyncio
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from freefall.audio import check
from freefall.safety import KillSwitch


@pytest.fixture
def rig(monkeypatch):
    state = SimpleNamespace(stop=KillSwitch(), events=[], frames=[], opened=False, closed=False)
    state.emit = lambda kind, value: state.events.append((kind, value))

    @contextmanager
    def stream(**settings):
        state.settings = settings
        state.opened = True
        try:
            for sample in state.frames:
                size = settings["blocksize"]
                data = sample.to_bytes(2, "little", signed=True) * size
                settings["callback"](data, size, None, None)
            yield
        finally:
            state.closed = True

    state.sound = SimpleNamespace(
        query_devices=Mock(return_value={"max_input_channels": 1, "default_samplerate": 48_000}),
        check_input_settings=Mock(), PortAudioError=OSError, RawInputStream=stream,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", state.sound)
    monkeypatch.setattr(check, "_DURATION", 0.03)
    return state


@pytest.mark.parametrize(("frames", "verdict"), [
    ([], "No audio received"),
    ([0] * 4, "No clear sound"),
    ([50] * 4, "No clear sound"),
    ([0, 8000, 0, 0], "No clear sound"),
    ([5000] * 4, "Microphone ready."),
    ([-32768] * 4, "Input is too loud"),
])
def test_default_input_verdict_and_bounded_levels(rig, frames, verdict):
    rig.frames = frames
    result = asyncio.run(check.check_microphone(rig.stop, rig.emit))
    assert result.startswith(verdict)
    assert rig.opened and rig.closed
    assert rig.settings["samplerate"] == 24_000
    assert rig.settings["channels"] == 1 and rig.settings["dtype"] == "int16"
    assert all(kind == "level" and 0 <= int(level) <= 100 for kind, level in rig.events)
    assert rig.events[-1] == ("level", "0")
    if verdict.startswith("Microphone ready"):
        assert any(int(level) > 0 for _, level in rig.events)
    if verdict.startswith("Input is too loud"):
        assert ("level", "100") in rig.events


def test_falls_back_to_native_input_rate(rig):
    rig.frames = [3000] * 3
    rig.sound.check_input_settings.side_effect = OSError("unsupported rate")
    result = asyncio.run(check.check_microphone(rig.stop, rig.emit))
    assert result.startswith("Microphone ready.")
    assert rig.settings["samplerate"] == 48_000
    assert rig.settings["blocksize"] == 1920


@pytest.mark.parametrize("failure", ["missing", "no_device", "denied"])
def test_unavailable_input_reports_actionable_safe_errors(rig, monkeypatch, failure):
    if failure == "missing":
        monkeypatch.setitem(sys.modules, "sounddevice", None)
        expected = "Audio support unavailable"
    elif failure == "no_device":
        rig.sound.query_devices.side_effect = OSError("private-device-id")
        expected = "No microphone found"
    else:
        rig.sound.RawInputStream = Mock(side_effect=PermissionError("private-device-id"))
        expected = "Cannot open the microphone"
    result = asyncio.run(check.check_microphone(rig.stop, rig.emit))
    assert expected in result and not rig.opened
    assert "private-device-id" not in result + str(rig.events)
    assert rig.events[-1] == ("level", "0")


def test_stopped_check_never_opens_the_device(rig):
    rig.stop.trigger("Stop")
    result = asyncio.run(check.check_microphone(rig.stop, rig.emit))
    assert "stopped" in result and not rig.opened
    rig.sound.query_devices.assert_not_called()


@pytest.mark.parametrize("cancel", [False, True])
def test_stalled_input_released_on_stop_and_cancellation(rig, monkeypatch, cancel):
    monkeypatch.setattr(check, "_DURATION", 4)

    async def run():
        task = asyncio.create_task(check.check_microphone(rig.stop, rig.emit))
        await asyncio.sleep(0)
        assert rig.opened
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            rig.stop.trigger("Stop")
            assert "stopped" in await task
        assert rig.closed and rig.events[-1] == ("level", "0")

    asyncio.run(asyncio.wait_for(run(), 1))
