"""OpenAI Realtime backend for the always-on session (gpt-realtime-2.1).

One persistent WebSocket with server VAD (barge-in cancels the reply), audio
in at 24 kHz, screen frames as still `input_image` conversation items, and
function calling. Realtime has no video input, so every frame is a separate
image item that stays in the context: we send changed regions when they are
small and delete old image items so the 128K context does not fill up.
"""
from __future__ import annotations

import asyncio
import base64
import json
import ssl
from collections import deque
from typing import Any, AsyncIterator, Sequence
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from ..providers.base import ProviderError
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage


def usage_from(u: dict[str, Any]) -> Usage:
    i = u.get("input_token_details") or {}
    o = u.get("output_token_details") or {}
    out = Usage(
        in_text=int(i.get("text_tokens") or 0),
        in_audio=int(i.get("audio_tokens") or 0),
        in_image=int(i.get("image_tokens") or 0),
        out_text=int(o.get("text_tokens") or 0),
        out_audio=int(o.get("audio_tokens") or 0),
    )
    if not i and u.get("input_tokens"):
        out.in_text = int(u["input_tokens"])
    if not o and u.get("output_tokens"):
        out.out_text = int(u["output_tokens"])
    return out


class OpenAIRealtimeBackend:
    max_fps = 1.0  # active speech only, unchanged frames are skipped
    audio_rate = 24_000
    prefers_crops = True
    keep_images = 2
    vendor = "openai"

    def __init__(
        self,
        model: str = "gpt-realtime-2.1",
        *,
        api_key: str | None,
        base_url: str = "https://api.openai.com/v1",
        silence_ms: int = 300,
        speak: bool = False,
        transcribe: str | None = "gpt-transcribe",
        voice: str = "marin",
    ):
        if not api_key:
            raise ProviderError(f"no {self.vendor} API key")
        self.model = model
        self.name = f"{self.vendor}-realtime:{model}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.silence_ms = silence_ms
        self.speak = speak
        self.voice = voice
        self.transcribe = transcribe
        self._ws = None
        self._cm = None
        self._lock = asyncio.Lock()
        self._images: list[str] = []
        self._seq = 0
        self.frames_sent = 0
        self.reconnects = 0
        self._interrupted = False
        self._responding = False
        self._updates: deque[str] = deque(maxlen=4)
        self._pending: dict[str, set[str]] = {}

    def url(self) -> str:
        return self.base_url.replace("https://", "wss://", 1) + "/realtime?" + urlencode({"model": self.model})

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        audio_in: dict[str, Any] = {
            "format": {"type": "audio/pcm", "rate": 24000},
            "noise_reduction": {"type": "near_field"},
            "turn_detection": {
                "type": "server_vad",
                "prefix_padding_ms": 300,
                "silence_duration_ms": self.silence_ms,
                "create_response": True,
                "interrupt_response": True,
            },
        }
        if self.transcribe:
            audio_in["transcription"] = {"model": self.transcribe}
        session: dict[str, Any] = {
            "type": "realtime",
            "instructions": system,
            "output_modalities": ["audio"] if self.speak else ["text"],
            "audio": {"input": audio_in},
            "tools": [
                {"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters}
                for t in tools
            ],
            "tool_choice": "auto",
        }
        if self.speak:
            session["audio"]["output"] = {"format": {"type": "audio/pcm", "rate": 24000}, "voice": self.voice}
        return {"type": "session.update", "session": session}

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self._cm = connect(
            self.url(),
            ssl=ssl.create_default_context(cafile=certifi.where()),
            additional_headers={"Authorization": f"Bearer {self._key}"},
            max_size=16 << 20,
            open_timeout=10, close_timeout=1,
        )
        self._ws = await self._cm.__aenter__()
        await self._send(self.session_update(system, tools))
        # No capture or audio until the selected model accepts this setup.
        if self.vendor == "openai":
            async with asyncio.timeout(10):
                while True:
                    msg = json.loads(await self._ws.recv())
                    if msg.get("type") == "session.updated":
                        break
                    if msg.get("type") == "error":
                        raise ProviderError("Realtime rejected the model or session settings.")

    async def _send(self, payload: dict) -> None:
        if self._ws is None:
            raise ProviderError("Realtime WebSocket is not connected")
        async with self._lock:
            await self._ws.send(json.dumps(payload))

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        from .base import resample_pcm16

        await self._send(
            {"type": "input_audio_buffer.append", "audio": base64.b64encode(resample_pcm16(pcm, rate, 24000)).decode()}
        )

    def image_content(self, frame: Frame) -> dict:
        return {"type": "input_image", "image_url": f"data:{frame.mime};base64,{frame.b64()}"}

    async def set_muted(self, muted: bool) -> None:
        if muted and self.vendor == "openai":
            await self._send({"type": "input_audio_buffer.clear"})

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        self._seq += 1
        item_id = f"img_{self._seq:06d}"
        content = [self.image_content(frame)]
        if note:
            content.insert(0, {"type": "input_text", "text": note})
        await self._send(
            {"type": "conversation.item.create", "item": {"id": item_id, "type": "message", "role": "user", "content": content}}
        )
        self._images.append(item_id)
        while len(self._images) > self.keep_images:
            old = self._images.pop(0)
            await self._send({"type": "conversation.item.delete", "item_id": old})
        self.frames_sent += 1
        return True

    async def send_text(self, text: str) -> None:
        if self.vendor == "openai":
            # Planner completion can race the user, tool outputs, or an
            # active reply. Wait for an idle turn without blocking the job.
            self._updates.append(text)
            await self._announce_updates()
            return
        await self._send(
            {
                "type": "conversation.item.create",
                "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
            }
        )
        await self._send({"type": "response.create"})

    async def _announce_updates(self) -> None:
        if not self._updates or self._interrupted or self._responding or self._pending:
            return
        self._responding = True
        notes = " ".join(self._updates)
        self._updates.clear()
        # A status update cannot start another chain of tools or become a
        # synthetic user instruction in the conversation history.
        await self._send({
            "type": "response.create",
            "response": {
                "tool_choice": "none",
                "instructions": (
                    "Briefly report this desktop status in the user's language. "
                    "A preview changes nothing. Never claim unverified work succeeded. " + notes
                ),
            },
        })

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        pending = self._pending.get(call_id)
        if self.vendor == "openai" and pending is None:
            return  # stale result from a previous utterance
        await self._send(
            {
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(result)},
            }
        )
        if pending is not None:
            self._pending.pop(call_id, None)
            pending.discard(call_id)
        if not pending and not self._interrupted:
            self._responding = True
            await self._send({"type": "response.create"})

    def interrupt(self) -> None:
        self._interrupted = True
        self._pending.clear()

    def _calls(self, output: list[dict]) -> list[LiveEvent]:
        # Argument deltas and .done can arrive for a response that the user
        # cancels. Only dispatch a finished turn, after validating the batch.
        calls = []
        pending: set[str] = set()
        for item in output:
            if item.get("type") != "function_call":
                continue
            call_id = item.get("call_id")
            if (not isinstance(call_id, str) or not call_id or call_id in pending
                    or item.get("status") != "completed"):
                raise ProviderError("Invalid or unfinished Realtime tool call.")
            args = json.loads(item.get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ProviderError("Invalid Realtime tool arguments.")
            pending.add(call_id)
            calls.append(LiveEvent("tool_call", call_id=call_id, name=item.get("name", ""), args=args))
        # All calls in a single turn share one continuation.
        self._pending.update({key: pending for key in pending})
        return calls

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            try:
                ev = json.loads(await self._ws.recv())
            except ConnectionClosed as exc:
                yield LiveEvent("error", text=f"closed ({exc.code})")
                yield LiveEvent("closed")
                return
            kind = ev.get("type", "")
            if kind == "response.created":
                self._interrupted = False
                self._responding = True
            elif kind in ("response.output_text.delta", "response.output_audio_transcript.delta") and not self._interrupted:
                yield LiveEvent("transcript_out", text=ev.get("delta", ""))
            elif kind == "response.output_audio.delta" and not self._interrupted:
                yield LiveEvent("audio_out", audio=base64.b64decode(ev.get("delta", "")))
            elif kind == "conversation.item.input_audio_transcription.delta":
                yield LiveEvent("transcript_in", text=ev.get("delta", ""))
            elif kind == "conversation.item.input_audio_transcription.completed":
                yield LiveEvent("transcript_in", text=ev.get("transcript", ""), final=True)
            elif kind == "input_audio_buffer.speech_started":
                if self.vendor == "openai":
                    self.interrupt()
                yield LiveEvent("activity", active=True)
            elif kind == "input_audio_buffer.speech_stopped":
                yield LiveEvent("activity", active=False)
            elif kind == "response.function_call_arguments.done" and self.vendor != "openai":
                try:
                    args = json.loads(ev.get("arguments") or "{}")
                except ValueError:
                    args = {"_raw": ev.get("arguments")}
                yield LiveEvent("tool_call", call_id=ev.get("call_id", ""), name=ev.get("name", ""), args=args)
            elif kind == "response.done":
                self._responding = False
                resp = ev.get("response") or {}
                if resp.get("status") == "cancelled":
                    yield LiveEvent("interrupted")
                elif self.vendor == "openai":
                    if resp.get("status") != "completed":
                        yield LiveEvent("error", text="Realtime response did not complete.")
                        yield LiveEvent("closed")
                        return
                    if not self._interrupted:
                        calls = self._calls(resp.get("output") or [])
                        stop = next((c for c in calls if c.name == "task" and c.args.get("op") == "stop"), None)
                        if stop:
                            # Stop wins over every action in the same turn.
                            # Still answer each call so the conversation resumes.
                            yield stop
                            for call in calls:
                                if call is not stop:
                                    await self.send_tool_result(call.call_id, call.name, {"ok": False, "error": "stopped"})
                        else:
                            for call in calls:
                                yield call
                if resp.get("usage"):
                    yield LiveEvent("usage", usage=usage_from(resp["usage"]))
                yield LiveEvent("turn_complete")
                await self._announce_updates()
            elif kind == "error":
                yield LiveEvent("error", text="Realtime session error.")
                yield LiveEvent("closed")
                return

    async def close(self) -> None:
        cm, self._cm, self._ws = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass


def create(model: str, config, **kw) -> OpenAIRealtimeBackend:
    return OpenAIRealtimeBackend(
        model or "gpt-realtime-2.1",
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
        **kw,
    )
