"""Realtime speech over an in-memory socket with fake PortAudio callbacks."""
import asyncio
import base64
import json
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from freefall.audio import conversation as chat
from freefall.safety import KillSwitch


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def send(self, payload):
        self.sent.append(json.loads(payload))

    async def recv(self):
        return await self.events.get()

    def feed(self, kind, **data):
        self.events.put_nowait(json.dumps({"type": kind, **data}))

    def of_type(self, kind):
        return [p for p in self.sent if p["type"] == kind]


async def until(check):
    async with asyncio.timeout(2):
        while not check():
            await asyncio.sleep(0.005)


@pytest.fixture
def rig(monkeypatch):
    socket = Socket()
    streams = {}

    @contextmanager
    def device(kind, **kwargs):
        streams[kind] = kwargs
        try:
            yield
        finally:
            del streams[kind]

    sound = SimpleNamespace(
        RawInputStream=lambda **kw: device("mic", **kw),
        RawOutputStream=lambda **kw: device("speaker", **kw),
        check_input_settings=Mock(), check_output_settings=Mock(), PortAudioError=OSError,
    )
    connect = Mock(return_value=socket)
    monkeypatch.setitem(sys.modules, "sounddevice", sound)
    monkeypatch.setattr(chat, "connect", connect)
    return SimpleNamespace(
        ws=socket, connect=connect, streams=streams, sound=sound,
        cfg=SimpleNamespace(api_key=lambda vendor: "fixture-token"), stop=KillSwitch(), events=[],
    )


def start(rig, **kwargs):
    rig.ws.feed("session.created")
    rig.ws.feed("session.updated")
    return asyncio.create_task(chat.converse(
        rig.cfg, rig.stop, lambda kind, text: rig.events.append((kind, text)), **kwargs,
    ))


def test_two_way_audio_transcripts_mute_and_stop(rig):
    async def run():
        muted = threading.Event()
        session = start(rig, muted=muted, voice="cedar")
        await until(lambda: "mic" in rig.streams)
        url, = rig.connect.call_args.args
        assert url == f"wss://api.openai.com/v1/realtime?model={chat.MODELS[0]}"
        assert rig.connect.call_args.kwargs["additional_headers"] == {"Authorization": "Bearer fixture-token"}
        setup = rig.ws.sent[0]["session"]
        assert setup["audio"]["output"]["voice"] == "cedar"
        assert setup["audio"]["input"]["turn_detection"]["interrupt_response"]
        assert [t["name"] for t in setup["tools"]] == ["propose_task"]
        assert all(s["samplerate"] == 24000 and s["channels"] == 1 for s in rig.streams.values())
        pcm = b"\x01\x12" * 480
        mic = rig.streams["mic"]["callback"]
        mic(pcm, 480, None, None)
        await until(lambda: rig.ws.of_type("input_audio_buffer.append"))
        assert base64.b64decode(rig.ws.sent[-1]["audio"]) == pcm
        muted.set()
        mic(pcm, 480, None, None)
        await until(lambda: rig.ws.of_type("input_audio_buffer.clear"))
        assert len(rig.ws.of_type("input_audio_buffer.append")) == 1
        rig.ws.feed("conversation.item.input_audio_transcription.completed", transcript="Cześć")
        rig.ws.feed("response.created")
        rig.ws.feed("response.output_audio.delta", item_id="reply", delta=base64.b64encode(pcm).decode())
        rig.ws.feed("response.output_audio_transcript.done", transcript="Witaj!")
        rig.ws.feed("response.done", response={"status": "completed", "output": []})
        await until(lambda: ("assistant", "Witaj!") in rig.events)
        assert ("user", "Cześć") in rig.events
        speaker = rig.streams["speaker"]["callback"]
        out = bytearray(len(pcm))
        speaker(out, 480, None, None)
        assert out == pcm
        muted.clear()
        await until(lambda: rig.events[-1] == ("state", "Listening"))
        mic(pcm, 480, None, None)
        await until(lambda: len(rig.ws.of_type("input_audio_buffer.append")) == 2)
        rig.stop.trigger("button")
        await asyncio.wait_for(session, 1)
        assert not rig.streams and rig.ws.closed
        assert not any(kind == "error" for kind, _ in rig.events)

    asyncio.run(run())


def test_interruption_truncates_to_played_pcm_and_rejects_late_tool_calls(rig):
    async def run():
        session = start(rig)
        await until(lambda: "speaker" in rig.streams)
        speaker = rig.streams["speaker"]["callback"]
        audio = base64.b64encode(b"\x01\x12" * 2400).decode()
        rig.ws.feed("response.created")
        rig.ws.feed("response.output_audio.delta", item_id="turn1", content_index=1, delta=audio)
        await until(lambda: ("state", "Speaking") in rig.events)
        out = bytearray(960)
        speaker(out, 480, None, None)
        assert any(out)
        call = {"type": "function_call", "name": "propose_task", "arguments": '{"task":"Open Notepad"}', "call_id": "c1"}
        rig.ws.feed("input_audio_buffer.speech_started")
        rig.ws.feed("response.output_audio.delta", item_id="turn1", delta=audio)
        rig.ws.feed("response.done", response={"status": "cancelled", "output": [call]})
        await until(lambda: rig.ws.of_type("conversation.item.truncate"))
        assert rig.ws.sent[-1] == {
            "type": "conversation.item.truncate", "item_id": "turn1", "content_index": 1, "audio_end_ms": 20,
        }
        speaker(out, 480, None, None)
        assert not any(out)
        assert not rig.ws.of_type("conversation.item.create")
        rig.ws.feed("response.created")
        rig.ws.feed("response.done", response={"status": "completed", "output": [
            dict(call, name="act", call_id="bad"), dict(call, arguments="{", call_id="broken"), call,
        ]})
        await until(lambda: rig.ws.of_type("response.create"))
        assert [text for kind, text in rig.events if kind == "proposal"] == ["Open Notepad"]
        results = [json.loads(p["item"]["output"]) for p in rig.ws.of_type("conversation.item.create")]
        assert [r["drafted"] for r in results] == [False, False, True]
        assert not any(r["executed"] for r in results)
        assert rig.ws.sent[-1]["response"]["tool_choice"] == "none"
        rig.stop.trigger("button")
        await session

    asyncio.run(run())


def test_socket_error_redacts_secrets_and_does_not_open_mic(rig):
    rig.ws.feed("error", error={"message": "invalid fixture-token", "code": "invalid_request_error"})
    asyncio.run(chat.converse(rig.cfg, rig.stop, lambda k, t: rig.events.append((k, t))))
    assert rig.events[-1][0] == "error" and "fixture-token" not in repr(rig.events)
    assert not rig.streams and rig.ws.closed
    rig.sound.check_input_settings.assert_not_called()


def test_stop_cancels_the_session_handshake(rig):
    async def run():
        session = asyncio.create_task(chat.converse(rig.cfg, rig.stop, lambda *args: None))
        await until(lambda: rig.ws.sent)
        rig.stop.trigger("stop")
        await asyncio.wait_for(session, 0.5)
        assert rig.ws.closed and not rig.streams

    asyncio.run(run())


def test_native_sample_rate_fallback_and_cancellation(rig):
    async def run():
        rig.sound.check_input_settings.side_effect = OSError()
        rig.sound.check_output_settings.side_effect = OSError()
        rig.sound.query_devices = Mock(return_value={"default_samplerate": 48000})
        session = start(rig)
        await until(lambda: rig.streams)
        assert rig.streams["mic"]["samplerate"] == rig.streams["speaker"]["samplerate"] == 48000
        rig.streams["mic"]["callback"](b"\x01\x22" * 960, 960, None, None)
        await until(lambda: rig.ws.of_type("input_audio_buffer.append"))
        assert len(base64.b64decode(rig.ws.sent[-1]["audio"])) == 960
        session.cancel()
        with pytest.raises(asyncio.CancelledError):
            await session
        assert not rig.streams and rig.ws.closed

    asyncio.run(run())
