"""Realtime speech over an in-memory socket with fake PortAudio callbacks."""
import asyncio
import base64
import io
import json
import queue
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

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
        rig.ws.feed("response.created")
        rig.ws.feed("response.done", response={"status": "completed", "output": [call]})
        await until(lambda: rig.events[-1] == ("state", "Listening"))
        assert [text for kind, text in rig.events if kind == "proposal"] == ["Open Notepad"]
        assert len(rig.ws.of_type("response.create")) == 1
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


@pytest.mark.parametrize("pace, detection", [
    ("Natural", {"type": "semantic_vad", "eagerness": "auto"}),
    ("Fast", {"type": "server_vad", "prefix_padding_ms": 300, "silence_duration_ms": 260}),
    ("Patient", {"type": "server_vad", "prefix_padding_ms": 300, "silence_duration_ms": 850}),
])
def test_pace_preserves_interruption_and_auto_reply(pace, detection):
    audio = chat._setup("marin", pace)["session"]["audio"]
    assert audio["input"]["turn_detection"] == dict(detection, create_response=True, interrupt_response=True)
    assert audio["input"]["noise_reduction"]["type"] == "near_field"


def test_streaming_captions_follow_the_current_turn_only(rig):
    async def run():
        session = start(rig, pace="Fast")
        await until(lambda: "mic" in rig.streams)
        assert rig.ws.sent[0]["session"]["audio"]["input"]["turn_detection"]["silence_duration_ms"] == 260
        rig.ws.feed("input_audio_buffer.speech_started", item_id="a")
        rig.ws.feed("input_audio_buffer.speech_stopped")
        rig.ws.feed("response.created", response={"id": "first"})
        rig.ws.feed("response.output_audio_transcript.delta", response_id="first", delta="Dzień ")
        rig.ws.feed("response.output_audio_transcript.delta", response_id="first", delta="dobry")
        await until(lambda: ("caption", "Dzień dobry") in rig.events)
        assert ("caption", "Dzień ") in rig.events
        rig.ws.feed("input_audio_buffer.speech_started", item_id="b")
        rig.ws.feed("response.output_audio_transcript.done", response_id="first", transcript="Stale")
        rig.ws.feed("response.done", response={"id": "first", "status": "cancelled"})
        rig.ws.feed("input_audio_buffer.speech_stopped")
        rig.ws.feed("response.created", response={"id": "second"})
        rig.ws.feed("conversation.item.input_audio_transcription.completed", item_id="b", transcript="Hi")
        rig.ws.feed("conversation.item.input_audio_transcription.completed", item_id="a", transcript="Stale")
        rig.ws.feed("response.output_audio_transcript.delta", response_id="first", delta="Stale")
        rig.ws.feed("response.done", response={"id": "first", "status": "cancelled"})
        rig.ws.feed("response.output_audio_transcript.delta", response_id="second", delta="Hello")
        rig.ws.feed("response.done", response={"id": "second", "status": "completed"})
        await until(lambda: ("assistant", "Hello") in rig.events)
        assert rig.events.count(("new_turn", "")) == 2
        assert ("caption", "Hello") in rig.events and ("user", "Hi") in rig.events
        assert not any("Stale" in text for _, text in rig.events)
        assert [s for kind, s in rig.events if kind == "assistant"] == ["Hello"]
        rig.stop.trigger("button")
        await session

    asyncio.run(run())


def test_audio_meter_throttles_and_resets_on_mute():
    audio = chat._Audio(KillSwitch(), threading.Event())
    events = []

    def emit(kind, text):
        events.append((kind, text))

    audio.meter(b"\x00\x80" * 480, emit)
    audio.meter(b"\x01\x22" * 480, emit)
    audio.meter(b"", emit)
    audio.meter(bytes(960), emit)
    assert events == [("level", "100"), ("level", "0"), ("level", "0")]


def test_contiguous_playback_across_short_audio_items():
    audio = chat._Audio(KillSwitch(), threading.Event())
    first, second = b"\x01\x10" * 240, b"\x02\x22" * 720
    for name, data in (("a", first), ("b", second)):
        audio.enqueue({"item_id": name, "delta": base64.b64encode(data).decode()})
    out = bytearray(960)
    audio.play(out, 480, None, None)
    assert out == first + second[:480]
    cut, = audio.interrupt()
    assert cut["item_id"] == "b" and cut["audio_end_ms"] == 10


def snapshot():
    data = io.BytesIO()
    Image.new("RGB", (32, 18), "navy").save(data, format="JPEG")
    return data.getvalue()


def test_explicit_image_waits_for_idle_is_sent_once_and_cannot_propose_actions(rig):
    async def run():
        share = queue.Queue(maxsize=1)
        session = start(rig, share=share)
        await until(lambda: rig.streams)
        rig.ws.feed("input_audio_buffer.speech_started")
        await until(lambda: ("new_turn", "") in rig.events)
        frame = snapshot()
        share.put_nowait(frame)
        await asyncio.sleep(0.025)
        assert not rig.ws.of_type("conversation.item.create")
        rig.ws.feed("input_audio_buffer.speech_stopped")
        rig.ws.feed("response.created")
        rig.ws.feed("response.output_audio.delta", item_id="r1", delta=base64.b64encode(bytes(960)).decode())
        rig.ws.feed("response.done", response={"status": "completed"})
        await until(lambda: ("state", "Speaking") in rig.events)
        await asyncio.sleep(0.025)
        assert not rig.ws.of_type("conversation.item.create")
        rig.streams["speaker"]["callback"](bytearray(960), 480, None, None)
        await until(lambda: rig.ws.of_type("response.create"))
        item = rig.ws.of_type("conversation.item.create")[0]["item"]
        assert item["type"] == "message" and item["role"] == "user"
        content, prompt = item["content"]
        assert content["type"] == "input_image" and content["image_url"].startswith("data:image/jpeg;base64,")
        assert base64.b64decode(content["image_url"].split(",")[1]) == frame
        assert prompt["type"] == "input_text"
        assert rig.ws.of_type("response.create")[0]["response"]["tool_choice"] == "none"
        assert len([e for e in rig.events if e[0] == "shared"]) == 1
        assert frame[:30].hex() not in repr(rig.events) and "base64" not in repr(rig.events)
        rig.ws.feed("response.created")
        call = {"type": "function_call", "name": "propose_task", "arguments": '{"task":"Click"}', "call_id": "c"}
        rig.ws.feed("response.done", response={"status": "completed", "output": [call]})
        await until(lambda: rig.ws.of_type("conversation.item.delete"))
        assert rig.ws.sent[-1] == {"type": "conversation.item.delete", "item_id": item["id"]}
        assert not any(k == "proposal" for k, _ in rig.events)
        assert len(rig.ws.of_type("conversation.item.create")) == 1
        rig.stop.trigger("button")
        await session

    asyncio.run(run())


def test_snapshot_rejected_locally_and_waiting_image_never_sent_after_stop(rig):
    async def run():
        share = queue.Queue(maxsize=1)
        session = start(rig, share=share)
        await until(lambda: rig.streams)
        share.put_nowait(b"fixture-token")
        await until(lambda: any(k == "error" for k, _ in rig.events))
        assert "fixture-token" not in repr(rig.events)
        rig.ws.feed("response.created")
        await until(lambda: ("caption", "") in rig.events)
        share.put_nowait(snapshot())
        rig.stop.trigger("button")
        await session
        assert not rig.ws.of_type("conversation.item.create")

    asyncio.run(run())


def test_auto_reply_racing_with_a_snapshot_does_not_retry_or_disconnect(rig):
    async def run():
        share = queue.Queue(maxsize=1)
        session = start(rig, share=share)
        await until(lambda: rig.streams)
        share.put_nowait(snapshot())
        await until(lambda: rig.ws.of_type("response.create"))
        request = rig.ws.of_type("response.create")[0]
        rig.ws.feed("response.created", response={"id": "auto"})
        rig.ws.feed("error", error={"event_id": request["event_id"],
                                    "code": "conversation_already_has_active_response"})
        rig.ws.feed("response.done", response={"id": "auto", "status": "completed"})
        await until(lambda: rig.ws.of_type("conversation.item.delete"))
        assert not any(kind == "error" for kind, _ in rig.events)
        assert len(rig.ws.of_type("response.create")) == 1 and not session.done()
        rig.stop.trigger("button")
        await session

    asyncio.run(run())


@pytest.mark.parametrize("invalid", [{"model": "gpt-live-1.1"}, {"voice": "invalid"}, {"pace": "unknown"}])
def test_invalid_settings_cannot_start_a_billed_session(rig, invalid):
    asyncio.run(chat.converse(rig.cfg, rig.stop, lambda k, t: rig.events.append((k, t)), **invalid))
    assert rig.events[-1][0] == "error"
    rig.connect.assert_not_called()


def test_interim_speech_is_cumulative_and_separate_from_task_drafts(rig):
    async def run():
        session = start(rig)
        await until(lambda: rig.streams)
        send = rig.ws.feed
        send("input_audio_buffer.speech_started", item_id="a")
        send("conversation.item.input_audio_transcription.delta", item_id="a", delta="Za")
        send("conversation.item.input_audio_transcription.delta", item_id="a", delta="trzymaj ")
        await until(lambda: ("partial_user", "Zatrzymaj") in rig.events)
        assert not any(kind in ("user", "proposal") for kind, _ in rig.events)
        send("input_audio_buffer.speech_started", item_id="b")
        send("conversation.item.input_audio_transcription.delta", item_id="a", delta="stale")
        send("conversation.item.input_audio_transcription.delta", item_id="b", delta="Cancel")
        send("conversation.item.input_audio_transcription.completed", item_id="b", transcript="Cancel the task.")
        send("conversation.item.input_audio_transcription.delta", item_id="b", delta="late")
        await until(lambda: ("user", "Cancel the task.") in rig.events)
        assert [v for k, v in rig.events if k == "partial_user"] == ["Za", "Zatrzymaj", "Cancel"]
        assert rig.events.count(("new_turn", "")) == 2
        rig.stop.trigger("Stop")
        await session

    asyncio.run(run())


def test_status_waits_for_a_pause_and_cannot_propose_a_task(rig):
    async def run():
        results = queue.Queue()
        session = start(rig, results=results)
        await until(lambda: rig.streams)
        rig.ws.feed("input_audio_buffer.speech_started")
        await until(lambda: ("new_turn", "") in rig.events)
        results.put_nowait("Task started.")
        await asyncio.sleep(0.04)
        assert not rig.ws.of_type("response.create")
        rig.ws.feed("input_audio_buffer.speech_stopped")
        rig.ws.feed("response.created", response={"id": "first"})
        await asyncio.sleep(0.04)
        assert not rig.ws.of_type("response.create")
        pcm = b"\x00\x20" * 480
        rig.ws.feed("response.output_audio.delta", item_id="first", delta=base64.b64encode(pcm).decode())
        rig.ws.feed("response.done", response={"id": "first", "status": "completed"})
        results.put_nowait("Task finished. fixture-token")
        await until(lambda: ("state", "Speaking") in rig.events)
        await asyncio.sleep(0.04)
        assert not rig.ws.of_type("response.create")
        rig.streams["speaker"]["callback"](bytearray(960), 480, None, None)
        await until(lambda: rig.ws.of_type("response.create"))
        event, = rig.ws.of_type("response.create")
        response = event["response"]
        assert response["tool_choice"] == "none" and response["tools"] == []
        assert response["output_modalities"] == ["audio"]
        assert "Task finished." in response["instructions"] and "Task started." not in response["instructions"]
        assert "fixture-token" not in str(response)
        rig.ws.feed("response.created", response={"id": "status"})
        rig.streams["mic"]["callback"](pcm, 480, None, None)
        await until(lambda: rig.ws.of_type("input_audio_buffer.append"))
        rig.ws.feed("response.output_audio.delta", item_id="status", delta=base64.b64encode(pcm).decode())
        rig.ws.feed("response.output_audio_transcript.done", transcript="Task finished.")
        bad_call = {"type": "function_call", "name": "propose_task", "call_id": "c",
                    "arguments": '{"task":"Open File Explorer"}'}
        rig.ws.feed("response.done", response={"id": "status", "status": "completed", "output": [bad_call]})
        await until(lambda: ("assistant", "Task finished.") in rig.events)
        out = bytearray(960)
        rig.streams["speaker"]["callback"](out, 480, None, None)
        assert out == pcm and not rig.ws.of_type("conversation.item.create")
        assert not any(k in {"user", "proposal", "partial_user"} for k, _ in rig.events)
        assert len(rig.ws.of_type("response.create")) == 1
        rig.stop.trigger("Stop")
        await session

    asyncio.run(run())


def test_racing_status_retries_once_without_ending_the_conversation(rig):
    async def run():
        results = queue.Queue()
        results.put_nowait("Task started.")
        session = start(rig, results=results)
        await until(lambda: rig.ws.of_type("response.create"))
        attempt = rig.ws.of_type("response.create")[0]
        rig.ws.feed("response.created", response={"id": "ordinary"})
        rig.ws.feed("error", error={"event_id": attempt["event_id"],
                                   "code": "conversation_already_has_active_response"})
        await asyncio.sleep(0.35)
        assert len(rig.ws.of_type("response.create")) == 1
        rig.ws.feed("response.done", response={"id": "ordinary", "status": "completed"})
        await until(lambda: len(rig.ws.of_type("response.create")) == 2)
        second = rig.ws.of_type("response.create")[1]
        assert second["event_id"] != attempt["event_id"]
        rig.ws.feed("error", error={"event_id": second["event_id"], "message": "driver secrets",
                                   "code": "conversation_already_has_active_response"})
        await until(lambda: any(k == "log" for k, _ in rig.events))
        assert "driver secrets" not in repr(rig.events)
        rig.ws.feed("input_audio_buffer.speech_started")
        await until(lambda: ("new_turn", "") in rig.events)
        results.put_nowait("Task failed.")
        rig.stop.trigger("Stop")
        await session
        assert len(rig.ws.of_type("response.create")) == 2

    asyncio.run(run())
