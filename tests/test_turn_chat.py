"""Synthetic PCM, scripted models and a fake COM speaker. No devices or network."""
import asyncio
import sys
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from freefall.audio import turn_chat as chat
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.safety import KillSwitch


@pytest.fixture
def rig(monkeypatch):
    events = []
    speaker, com = Mock(), Mock()
    speaker.WaitUntilDone.return_value = True
    dispatch = Mock(return_value=speaker)
    monkeypatch.setitem(sys.modules, "pythoncom", com)
    monkeypatch.setitem(sys.modules, "win32com.client", SimpleNamespace(Dispatch=dispatch))
    closed = AsyncMock()
    monkeypatch.setattr(chat, "aclose_all", closed)
    rig = SimpleNamespace(
        stop=KillSwitch(), events=events, speaker=speaker, com=com, closed=closed,
        cfg=Config(provider="fake:demo", stt="fake:Hello"),
        emit=lambda kind, text: events.append((kind, text)), recording=False, turns=1,
        provider=FakeProvider(script="<speak>click 1 2</speak>"),
    )
    monkeypatch.setattr(chat, "get_provider", lambda *_: rig.provider)

    async def microphone(rate):
        if not rig.turns:
            return
        rig.turns -= 1
        rig.recording = True
        try:
            yield b"\x00\x30" * (rate // 10), rate
            yield bytes(rate), rate  # Half a second of silence ends the utterance.
        finally:
            rig.recording = False

    monkeypatch.setattr(chat, "mic_chunks", microphone)
    return rig


def test_audio_in_plain_text_out_and_bounded_memory(rig):
    rig.turns = 7
    mic_states = []
    rig.speaker.Speak.side_effect = lambda *_: mic_states.append(rig.recording)
    asyncio.run(chat.converse(rig.cfg, rig.stop, rig.emit))
    assert mic_states == [False] * 7
    assert rig.speaker.Speak.call_args_list == [call("<speak>click 1 2</speak>", 1 | 16)] * 7
    assert ("user", "Hello") in rig.events and ("assistant", "<speak>click 1 2</speak>") in rig.events
    assert {kind for kind, _ in rig.events} == {"user", "assistant", "state"}
    assert all(not c["images"] for c in rig.provider.calls)
    assert len(rig.provider.calls[-1]["messages"]) == 10  # System, four exchanges, latest question.
    assert rig.com.CoInitialize.call_count == rig.com.CoUninitialize.call_count == 7
    rig.closed.assert_awaited_once()


def test_mute_and_stop_close_a_stalled_microphone(rig, monkeypatch):
    async def run():
        opened, closed = asyncio.Event(), asyncio.Event()
        muted = threading.Event()

        async def stalled(rate):
            try:
                opened.set()
                yield b"\x00\x30" * (rate // 10), rate
                await asyncio.Future()
            finally:
                closed.set()

        monkeypatch.setattr(chat, "mic_chunks", stalled)
        task = asyncio.create_task(chat.converse(rig.cfg, rig.stop, rig.emit, muted=muted))
        async with asyncio.timeout(2):
            await opened.wait()
            muted.set()
            await closed.wait()
            opened.clear()
            closed.clear()
            muted.clear()
            await opened.wait()
            rig.stop.trigger("button")
            await task
            assert closed.is_set()
        assert not rig.provider.calls
        rig.speaker.Speak.assert_not_called()

    asyncio.run(run())


def test_stop_purges_speech_and_releases_com(rig):
    rig.speaker.WaitUntilDone.side_effect = lambda _: rig.stop.trigger("button")
    asyncio.run(chat.converse(rig.cfg, rig.stop, rig.emit))
    assert rig.speaker.Speak.call_args_list[-1] == call("", 1 | 2 | 16)
    rig.com.CoUninitialize.assert_called_once()
    assert not any(kind == "error" for kind, _ in rig.events)


def test_credentials_stay_out_of_transcripts_prompts_and_playback(rig, monkeypatch):
    rig.cfg.stt = "fake:fixture-secret"
    rig.provider = FakeProvider(script="fixture-secret")
    monkeypatch.setattr(rig.cfg, "api_key", lambda vendor: "fixture-secret")
    asyncio.run(chat.converse(rig.cfg, rig.stop, rig.emit))
    assert ("user", "[redacted]") in rig.events and ("assistant", "[redacted]") in rig.events
    assert rig.provider.calls[0]["messages"][-1].content == "[redacted]"
    rig.speaker.Speak.assert_called_once_with("[redacted]", 1 | 16)


@pytest.mark.parametrize("failure", [False, True])
def test_pending_request_can_be_stopped_and_errors_are_private(rig, monkeypatch, failure):
    async def transcribe(*args):
        if failure:
            raise RuntimeError("sensitive provider message")
        rig.stop.trigger("button")
        await asyncio.Future()

    monkeypatch.setattr(chat, "make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
    asyncio.run(asyncio.wait_for(chat.converse(rig.cfg, rig.stop, rig.emit), 2))
    assert any(kind == "error" for kind, _ in rig.events) == failure
    assert "sensitive" not in repr(rig.events)
    assert not rig.recording and not rig.provider.calls
    rig.closed.assert_awaited_once()
