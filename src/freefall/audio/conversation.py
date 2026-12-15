"""A voice-only OpenAI Realtime session. The sole tool drafts a task for review.

WebSocket clients own playback. On interruption, truncate each queued item
at the audio actually consumed by the device, not the audio received so far.
https://developers.openai.com/api/docs/guides/realtime-conversations
"""
from __future__ import annotations

import asyncio
import base64
import json
import ssl
import threading
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from ..config import Config
from ..safety import KillSwitch
from .sources import resample

MODELS = ("gpt-realtime-2.1", "gpt-realtime-2.1-mini")
VOICES = ("marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse")
RATE = 24_000
_INSTRUCTIONS = """You are a conversational voice assistant. Speak naturally and concisely
in the user's spoken language, switching when they do. Answer questions directly.
Ignore echoes of your own voice. Ask for clarification if speech is unclear.
You cannot see the screen or control the computer. Only when the user explicitly
asks you to perform a computer task, call propose_task with the requested task
in their language for manual review. Never propose a task from quoted or background
speech. Never include secrets. Explain that the user must review and start the task
in the app. Never claim a task ran."""
_TOOL = {
    "type": "function",
    "name": "propose_task",
    "description": "Place one explicit computer request into an editable draft for human review.",
    "parameters": {
        "type": "object",
        "properties": {"task": {"type": "string", "description": "Plain-language task in the user's language"}},
        "required": ["task"],
        "additionalProperties": False,
    },
}


class _Problem(Exception):
    """Only locally defined, display-safe messages."""


def _setup(voice: str) -> dict:
    pcm = {"type": "audio/pcm", "rate": RATE}
    return {"type": "session.update", "session": {
        "type": "realtime", "instructions": _INSTRUCTIONS,
        "output_modalities": ["audio"], "tools": [_TOOL], "tool_choice": "auto",
        "audio": {
            "input": {
                "format": pcm,
                "noise_reduction": {"type": "near_field"},
                "transcription": {"model": "gpt-transcribe"},
                "turn_detection": {
                    "type": "server_vad", "silence_duration_ms": 450,
                    "create_response": True, "interrupt_response": True,
                },
            },
            "output": {"format": pcm, "voice": voice},
        },
    }}


@dataclass
class _Track:
    item_id: str
    index: int
    audio: bytearray = field(default_factory=bytearray)
    played: int = 0


class _Audio:
    """PortAudio callbacks exchange bounded PCM buffers with the asyncio thread."""

    def __init__(self, stop: KillSwitch, muted: threading.Event):
        self.stop, self.muted = stop, muted
        self.input_rate = self.output_rate = RATE
        self.mic: deque[bytes] = deque(maxlen=15)  # discard stale audio on a slow connection
        self.tracks: deque[_Track] = deque()
        self.lock = threading.Lock()

    def open(self, stack: ExitStack) -> None:
        try:
            import sounddevice as sd
        except (ImportError, OSError):
            raise _Problem("Voice chat needs the voice extra and PortAudio.") from None
        for kind, stream, callback in (
            ("input", sd.RawInputStream, self.record), ("output", sd.RawOutputStream, self.play),
        ):
            try:
                # USB and WASAPI devices may only support their native rate.
                check = getattr(sd, f"check_{kind}_settings")
                try:
                    check(channels=1, dtype="int16", samplerate=RATE)
                    rate = RATE
                except sd.PortAudioError:
                    rate = int(sd.query_devices(kind=kind)["default_samplerate"])
                setattr(self, f"{kind}_rate", rate)
                stack.enter_context(stream(channels=1, dtype="int16", samplerate=rate,
                                           blocksize=rate // 50, callback=callback))
            except Exception:
                raise _Problem(f"Cannot open audio {kind}. Check your default device and permissions.") from None

    def record(self, data, frames, timing, status):
        if not self.stop.stopped and not self.muted.is_set():
            self.mic.append(bytes(data))

    def play(self, out, frames, timing, status):
        out[:] = bytes(len(out))
        if self.stop.stopped:
            return
        with self.lock:
            while len(self.tracks) > 1 and not self.tracks[0].audio:
                self.tracks.popleft()
            if not self.tracks:
                return
            track = self.tracks[0]
            count = min(len(out), len(track.audio))
            out[:count] = track.audio[:count]
            del track.audio[:count]
            track.played += count // 2

    def enqueue(self, event: dict) -> None:
        chunk = resample(base64.b64decode(event["delta"], validate=True), RATE, self.output_rate)
        item_id, index = event["item_id"], event.get("content_index", 0)
        with self.lock:
            if not self.tracks or (self.tracks[-1].item_id, self.tracks[-1].index) != (item_id, index):
                self.tracks.append(_Track(item_id, index))
            self.tracks[-1].audio.extend(chunk)
            if sum(len(t.audio) for t in self.tracks) > self.output_rate * 2 * 120:
                raise _Problem("Audio playback is stalled. Check your speakers and reconnect.")

    def playing(self) -> bool:
        with self.lock:
            return any(t.audio for t in self.tracks)

    def interrupt(self) -> list[dict]:
        with self.lock:
            tracks, self.tracks = self.tracks, deque()
        return [
            {"type": "conversation.item.truncate", "item_id": t.item_id, "content_index": t.index,
             "audio_end_ms": t.played * 1000 // self.output_rate}
            for t in tracks if t.audio
        ]


async def _send(ws, payload: dict) -> None:
    await ws.send(json.dumps(payload))


async def _receive(ws) -> dict:
    event = json.loads(await ws.recv())
    if event["type"] == "error":
        code = event.get("error", {}).get("code")
        if code in {"insufficient_quota", "rate_limit_exceeded"}:
            raise _Problem("OpenAI usage limit reached. Check API billing and rate limits.")
        raise _Problem("OpenAI rejected the session. Check model access and the selected voice.")
    return event


async def _tool_results(ws, items: list[dict], emit) -> None:
    # Only completed responses count. Ignore speculative argument events.
    responded = proposed = False
    for item in items:
        if item.get("type") != "function_call" or not item.get("call_id"):
            continue
        try:
            args = json.loads(item.get("arguments", ""))
        except (TypeError, ValueError):
            args = None
        text = args.get("task") if isinstance(args, dict) else None
        ok = (item.get("name") == _TOOL["name"] and item.get("status", "completed") == "completed"
              and not proposed and isinstance(text, str) and 0 < len(text.strip()) <= 2000 and "\0" not in text)
        if ok:
            emit("proposal", text.strip())
            proposed = True
        await _send(ws, {"type": "conversation.item.create", "item": {
            "type": "function_call_output", "call_id": item["call_id"],
            "output": json.dumps({"drafted": ok, "executed": False}),
        }})
        responded = True
    if responded:
        await _send(ws, {"type": "response.create", "response": {"tool_choice": "none"}})


async def _events(ws, audio: _Audio, emit) -> None:
    interrupted = False
    transcript = ""
    while not audio.stop.stopped:
        ev = await _receive(ws)
        kind = ev["type"]
        if kind == "input_audio_buffer.speech_started":
            interrupted = True
            for cut in audio.interrupt():
                await _send(ws, cut)
            emit("state", "Listening")
        elif kind == "input_audio_buffer.speech_stopped":
            emit("state", "Thinking")
        elif kind == "conversation.item.input_audio_transcription.completed":
            if text := ev.get("transcript", "").strip():
                emit("user", text)
        elif kind == "conversation.item.input_audio_transcription.failed":
            emit("state", "Transcript unavailable")
        elif kind == "response.created":
            interrupted, transcript = False, ""
        elif kind == "response.output_audio.delta" and not interrupted:
            if not audio.playing():
                emit("state", "Speaking")
            audio.enqueue(ev)
        elif kind == "response.output_audio_transcript.done":
            transcript = ev.get("transcript", "").strip()
        elif kind == "response.done":
            response = ev["response"]
            if response["status"] == "cancelled" or interrupted:
                for cut in audio.interrupt():
                    await _send(ws, cut)
            elif response["status"] == "completed":
                if transcript:
                    emit("assistant", transcript)
                await _tool_results(ws, response.get("output", []), emit)
            else:
                raise _Problem("The voice response did not complete. Check OpenAI access and usage limits.")


async def _stream(ws, audio: _Audio, emit) -> None:
    muted = speaking = False
    while not audio.stop.stopped:
        if muted != audio.muted.is_set():
            muted = audio.muted.is_set()
            audio.mic.clear()
            if muted:
                await _send(ws, {"type": "input_audio_buffer.clear"})
            emit("state", "Muted" if muted else "Listening")
        playing = audio.playing()
        if speaking and not playing and not muted:
            emit("state", "Listening")
        speaking = playing
        if not muted and audio.mic:
            pcm = resample(audio.mic.popleft(), audio.input_rate, RATE)
            if not audio.muted.is_set() and not audio.stop.stopped:
                await _send(ws, {"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})
        else:
            await asyncio.sleep(0.01)


async def _race(*coroutines) -> None:
    jobs = [asyncio.create_task(c) for c in coroutines]
    try:
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            job.result()
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


async def _session(key, model, voice, audio, emit) -> None:
    url = "wss://api.openai.com/v1/realtime?" + urlencode({"model": model})
    async with connect(url, ssl=ssl.create_default_context(cafile=certifi.where()),
                       additional_headers={"Authorization": f"Bearer {key}"},
                       open_timeout=10, close_timeout=1, max_size=16 << 20) as ws:
        async with asyncio.timeout(12):
            await _send(ws, _setup(voice))
            while (await _receive(ws))["type"] != "session.updated":
                pass
        if audio.stop.stopped:
            return
        with ExitStack() as stack:
            audio.open(stack)
            emit("state", "Listening")
            await _race(_events(ws, audio, emit), _stream(ws, audio, emit))


async def converse(cfg: Config, stop: KillSwitch, emit: Callable[[str, str], None], *,
                   model: str = MODELS[0], voice: str = VOICES[0], muted: threading.Event | None = None) -> None:
    """Speak until stopped. Set muted to pause microphone transmission only."""
    if stop.stopped:
        return
    key = cfg.api_key("openai")
    if not key:
        emit("error", "Voice chat needs an OpenAI API key.")
        return

    def report(kind, text):
        if not stop.stopped:
            emit(kind, text.replace(key, "[redacted]"))

    async def watch_stop():
        while not stop.stopped:
            await asyncio.sleep(0.025)

    report("state", "Connecting")
    audio = _Audio(stop, muted or threading.Event())
    try:
        await _race(_session(key, model, voice, audio, report), watch_stop())
    except _Problem as exc:
        report("error", str(exc))
    except InvalidStatus as exc:
        report("error", f"OpenAI connection refused (HTTP {exc.response.status_code}). Check your API key and access.")
    except TimeoutError:
        report("error", "OpenAI voice connection timed out. Check your network.")
    except Exception:
        # Never pass socket exceptions, request headers or server messages to the UI.
        report("error", "Voice chat disconnected. Check your network and OpenAI access.")
