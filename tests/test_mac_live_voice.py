"""Exercise the Swift client's Live event sequence without hardware or a network."""
import asyncio
import base64
import json
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall.config import Config
from freefall.live import gpt_live, match_ax, openai
from freefall.live.base import LiveEvent
from freefall.server.session import HEADER, Session
from freefall.types import Frame

GPT = "openai-live:gpt-live-1.1"
REALTIME = "openai-realtime:gpt-realtime-2.1"


class Socket:
    def __init__(self, *events):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        for event in events:
            self.incoming.put_nowait(event)

    async def send(self, data):
        item = json.loads(data) if isinstance(data, str) else data
        self.sent.append(item)
        if isinstance(item, dict) and item["type"] == "session.close":
            self.incoming.put_nowait({"type": "session.closed"})

    async def recv(self):
        return json.dumps(await self.incoming.get())

    async def close(self):
        self.closed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    def messages(self, kind):
        return [item for item in self.sent if isinstance(item, dict) and item["type"] == kind]


async def until(condition):
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(0.005)


def event(kind, **data):
    return json.dumps({"type": kind, "data": data})


def call(key="call_1", name="act", status="completed"):
    return {"type": "function_call", "call_id": key, "name": name, "status": status,
            "arguments": json.dumps({"lines": ["press cmd+t"]})}


def done(*items, status="completed"):
    return {"type": "response.done", "response": {"status": status, "output": list(items)}}


def test_voice_only_does_not_create_screen_pump_or_start_a_task(monkeypatch):
    async def run():
        monkeypatch.setenv("OPENAI_API_KEY", "test-openai")
        socket = Socket({"type": "session.started"})
        connect = AsyncMock(return_value=socket)
        monkeypatch.setattr(gpt_live, "connect", connect)
        # Voice-only should not even construct a screen provider or decider.
        s = Session(Config(decider="invalid", grounder="invalid"), Socket())
        await s.receive(event("live.start", provider=GPT, speak=True))
        await until(lambda: s.live is not None)
        assert connect.call_args.args == ("wss://api.openai.com/v1/live/sessions",)
        setup = socket.sent[0]["session"]
        assert setup["delegation"]["type"] == "client" and setup["store"] is False
        assert setup["model"] == "gpt-live-1.1" and setup["audio"]["output"]["voice"] == "marin"
        assert s.live.resolver is None and len(s.live.loops) == 2
        s.media(HEADER.pack(1, 0.0, 1) + b"a frame must never be read")
        assert s.ring.newest() is None
        assert (await s.live_act(["press cmd+t"]))[0].startswith("denied")
        with pytest.raises(ValueError, match="voice-only"):
            await s.call("observe")
        with pytest.raises(ValueError, match="voice-only"):
            await s.call("run_task", text="Example")
        await s.live._on_event(LiveEvent("tool_call", name="task", args={"op": "delegate", "text": "unsafe"}))
        assert not s.live.tasks and s.job is None
        pcm = HEADER.pack(2, 0.0, 1) + bytes(1920)
        s.media(pcm)
        await s.receive(event("live.mute", muted=True))
        s.media(pcm)
        assert s.live.audio_q.empty() and not socket.messages("session.input_audio.append")
        await s.receive(event("live.mute", muted=False))
        s.media(pcm)
        await until(lambda: socket.messages("session.input_audio.append"))
        assert socket.messages("session.input_audio.mute") and socket.messages("session.input_audio.unmute")
        socket.incoming.put_nowait({"type": "session.input_transcript.delta", "delta": "Open", "end_ms": 20})
        socket.incoming.put_nowait({"type": "session.input_transcript.delta", "delta": " Finder", "end_ms": 210})
        socket.incoming.put_nowait({"type": "session.input_transcript.delta", "delta": "Wait", "start_ms": 1200})
        socket.incoming.put_nowait({"type": "session.delegation.created",
                                    "delegation": {"target": "client", "id": "dlg"}})
        socket.incoming.put_nowait({"type": "session.output_audio.delta", "delta": "AAAAAA=="})
        await until(lambda: any(isinstance(i, bytes) for i in s.ws.sent))
        assert any(item["data"]["who"] == "agent" and item["data"]["active"]
                   for item in s.ws.messages("live.activity"))
        assert any(m["data"]["text"] == "Open Finder" and m["data"]["final"]
                   for m in s.ws.messages("live.transcript"))
        assert [m["delegation_id"] for m in socket.messages("session.thinking.append")] == ["dlg"]
        assert not s.job and not s.ws.messages("computer.commands")
        await s.live_stop()
        assert socket.closed and socket.messages("session.close")
        assert [m["data"]["on"] for m in s.ws.messages("live.state")] == [True, False]
        await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("spec", [REALTIME, REALTIME + "-mini"])
def test_realtime_spoken_setup_and_socket_failure_cleanup(monkeypatch, spec):
    async def run():
        monkeypatch.setenv("OPENAI_API_KEY", "test-openai")
        socket = Socket({"type": "session.created"}, {"type": "session.updated"})
        monkeypatch.setattr(openai, "connect", lambda *args, **kwargs: socket)
        s = Session(Config(decider="local"), Socket())
        await s.receive(event("live.start", provider=spec, speak=True, voice="cedar"))
        await until(lambda: s.live is not None)
        session = socket.sent[0]["session"]
        assert session["output_modalities"] == ["audio"]
        assert session["audio"]["output"]["voice"] == "cedar"
        assert session["audio"]["input"]["noise_reduction"]["type"] == "near_field"
        assert s.live.resolver.grounder is None and len(s.live.loops) == 3
        await s.receive(event("live.mute", muted=True))
        assert socket.messages("input_audio_buffer.clear")
        socket.incoming.put_nowait({"type": "error", "error": {"message": "sensitive"}})
        await until(lambda: len(s.ws.messages("live.state")) == 2)
        assert s.live is None and socket.closed
        assert "sensitive" not in str(s.ws.sent)
        await s.close()

    asyncio.run(run())


def test_stop_interrupts_connection_before_microphone_or_screen(monkeypatch):
    async def run():
        monkeypatch.setenv("OPENAI_API_KEY", "test-openai")
        socket = Socket()
        monkeypatch.setattr(openai, "connect", lambda *args, **kwargs: socket)
        s = Session(Config(decider="local"), Socket())
        await s.receive(event("live.start", provider=REALTIME))
        assert s.live is None and s.live_connecting()
        s.media(HEADER.pack(2, 0.0, 1) + bytes(1024))
        await s.receive(event("live.stop"))
        assert not s.audio and s.live is None and not s.live_connecting()
        assert socket.closed and [m["type"] for m in socket.sent] == ["session.update"]
        assert not s.ws.messages("live.state")[0]["data"]["on"]
        await s.close()

    asyncio.run(run())


def test_missing_key_notifies_client_without_exposing_provider_errors(monkeypatch):
    async def run():
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        s = Session(Config(decider="local"), Socket())
        await s.receive(event("live.start", provider=GPT))
        await until(lambda: not s.live_connecting())
        assert s.live is None
        response = s.ws.messages("live.state")[0]["data"]
        assert response["error"] and not response["on"]
        await s.close()

    asyncio.run(run())


def test_cancelled_calls_late_audio_and_provisional_arguments_are_ignored():
    async def run():
        b = openai.OpenAIRealtimeBackend(api_key="test-openai")
        b._ws = Socket(
            {"type": "response.created"},
            {"type": "response.function_call_arguments.done", "call_id": "early", "name": "act"},
            {"type": "input_audio_buffer.speech_started"},
            {"type": "response.output_audio.delta", "delta": base64.b64encode(b"stale").decode()},
            done(call("stale")),
            {"type": "response.created"},
            done(call("cancelled"), status="cancelled"),
            {"type": "response.created"},
            done(call("first"), call("second")),
            {"type": "error"},
        )
        events = [ev async for ev in b.events()]
        assert [e.call_id for e in events if e.kind == "tool_call"] == ["first", "second"]
        assert not [e for e in events if e.kind == "audio_out"]
        await b.send_tool_result("second", "act", {})
        assert not b._ws.messages("response.create")
        await b.send_tool_result("first", "act", {})
        await b.send_tool_result("first", "act", {})
        assert len(b._ws.messages("response.create")) == 1
        assert len(b._ws.messages("conversation.item.create")) == 2

    asyncio.run(run())


def test_voice_interruption_flushes_output_and_cancels_pending_action():
    async def run():
        s = Session(Config(provider="fake:demo", decider="local", live_provider="fake:fixture"))
        await s.live_start()
        a = s.live
        a.backend.vendor = "openai"
        a._reply = AsyncMock()
        unblocked = asyncio.Event()
        a.tool_act = AsyncMock(side_effect=unblocked.wait)
        s.ws = Socket()
        await a._on_event(LiveEvent("tool_call", name="act"))
        await until(lambda: a.tool_act.await_count)
        task, = a.tasks
        await a._on_event(LiveEvent("activity", active=True))
        await until(task.done)
        assert task.cancelled() and s.ws.messages("live.activity")[0]["data"]["interrupted"]
        await s.close()

    asyncio.run(run())


def test_ax_polish_accents_ordinals_ambiguous_targets():
    fields = [dict(role="AXButton", title="Wyświetl", x=0, y=y, w=60, h=20) for y in (20, 60)]
    assert match_ax("drugi przycisk wyswietl", fields)[0]["y"] == 60
    assert match_ax("przycisk Wyświetl", fields) is None


def test_changed_frame_invalidates_refs_and_typing_keeps_literal_at_sign():
    async def run():
        s = Session(Config(provider="fake:demo", decider="local", live_provider="fake:fixture"))
        s.capabilities.add("ax.query")
        s.ax_query = AsyncMock(return_value=[dict(role="AXButton", title="Open", x=0, y=0, w=60, h=20)])
        s.ring.push(Frame(b"a", 200, 200, 1))
        await s.live_start()
        a = s.live
        ref = (await a.tool_find("Open button"))["ref"]
        assert await a._resolve_line(f'type "hello @{ref}"') == (f'type "hello @{ref}"', None)
        s.ring.push(Frame(b"b", 200, 200, 2, changed=True))
        result = await a.tool_act([f"click @{ref}"])
        assert not result["ok"] and "unknown ref" in result["error"]
        await s.close()

    asyncio.run(run())


def test_audio_queue_remains_bounded_during_stalls():
    async def run():
        s = Session(Config(decider="local", live_provider="fake:fixture"))
        await s.live_start()
        a = s.live
        for n in range(90):
            a.feed_audio(bytes([n]) * 2400)
        assert a.audio_q.qsize() == 20
        assert a.audio_q.get_nowait()[0] == 70
        await s.close()

    asyncio.run(run())


def test_live_risk_check_retains_spoken_label_after_coordinate_resolution():
    async def run():
        s = Session(Config(provider="fake:demo", decider="local", live_provider="fake:fixture"))
        s.capabilities.add("ax.query")
        s.ax_query = AsyncMock(return_value=[dict(role="AXButton", title="Delete", x=0, y=0, w=60, h=20)])
        s.ring.push(Frame(b"a", 200, 200, 1))
        await s.live_start()
        a = s.live
        ref = (await a.tool_find("Delete button"))["ref"]
        for target in ('@"Delete button"', f"@{ref}"):
            result = await a.tool_act(["click " + target])
            assert result["simulated"] and "would ask user" in result["done"][0]
        await s.close()

    asyncio.run(run())


def test_openai_frame_window_always_contains_a_full_screen():
    async def run():
        def frame(image):
            buf = BytesIO()
            image.save(buf, "JPEG")
            return Frame(buf.getvalue(), image.width, image.height, 0)

        s = Session(Config(provider="fake:demo", decider="local", live_provider="fake:fixture"))
        await s.live_start()
        a = s.live
        a.backend.prefers_crops = True
        image = Image.new("RGB", (640, 480))
        prior, full, note = a._prepare(frame(image), None, False)
        assert not note and full.width == image.width
        image.paste("white", (16, 16, 52, 52))
        prior, crop, note = a._prepare(frame(image), prior, False)
        assert note and crop.width < image.width
        image.paste("white", (225, 128, 260, 162))
        _, full, note = a._prepare(frame(image), prior, True)
        assert not note and full.width == image.width
        await s.close()

    asyncio.run(run())
