"""Voice-only GPT-Live via the macOS client. Draft review happens in Swift.

No vision pump, screen commands, transcription-triggered tools or hosted
Responses backend. Share the Windows session format and caption grouping.
"""
from __future__ import annotations

import asyncio
import base64
import json
import ssl
from contextlib import suppress
from uuid import uuid4

import certifi
from websockets.asyncio.client import connect

from ..audio.gpt_live import MODEL, URL, Transcript, client_delegation, context_event, session_start
from ..providers.base import ProviderError
from .base import LiveEvent

_INSTRUCTIONS = """Speak briefly in the user's language and listen for corrections.
You cannot see the Mac, access files or operate the computer in this conversation.
For an explicit computer request, tell the user they can review their latest spoken
request in the app before starting a separate task. Never claim work was performed."""


class GPTLiveBackend:
    voice_only = True
    max_fps = 0.0
    audio_rate = 24_000
    prefers_crops = False
    model = MODEL
    name = f"openai-live:{MODEL}"

    def __init__(self, key: str, *, voice: str, speak: bool):
        if not key:
            raise ProviderError("GPT-Live needs an OpenAI API key.")
        if voice != "marin":
            raise ProviderError("Choose Marin for GPT-Live.")
        self._key = key
        self.speak = speak
        self.voice = voice
        self.ws = None
        self.started = False

    async def connect(self, system, tools):
        if tools or system:
            raise ProviderError("GPT-Live supports voice-only sessions here.")
        self.ws = await connect(
            URL, ssl=ssl.create_default_context(cafile=certifi.where()),
            additional_headers={"Authorization": f"Bearer {self._key}"},
            open_timeout=10, close_timeout=1, max_size=16 << 20,
        )
        async with asyncio.timeout(10):
            await self.ws.send(json.dumps(session_start(self.voice, instructions=_INSTRUCTIONS)))
            while not self.started:
                msg = json.loads(await self.ws.recv())
                if msg.get("type") in {"error", "session.closed"}:
                    raise ProviderError("GPT-Live did not accept the session.")
                self.started = msg.get("type") == "session.started"

    async def send_audio(self, pcm: bytes, rate: int):
        if not self.started or rate != self.audio_rate or len(pcm) % 2:
            raise ProviderError("Invalid GPT-Live audio stream.")
        await self.ws.send(json.dumps({
            "type": "session.input_audio.append", "audio": base64.b64encode(pcm).decode("ascii"),
        }))

    async def set_muted(self, muted: bool):
        kind = "session.input_audio.mute" if muted else "session.input_audio.unmute"
        await self.ws.send(json.dumps({"type": kind, "event_id": uuid4().hex}))

    async def events(self):
        # Duplex speech has independent caption timelines and no response.done.
        captions = {"in": Transcript(), "out": Transcript()}
        while self.started:
            for who, caption in captions.items():
                if caption.due():
                    yield LiveEvent("transcript_" + who, text=caption.flush(), final=True)
                    if who == "in":
                        yield LiveEvent("activity", active=False)
            try:
                async with asyncio.timeout(0.2):
                    event = json.loads(await self.ws.recv())
            except TimeoutError:
                continue
            kind = event.get("type")
            if kind == "session.output_audio.delta" and self.speak:
                yield LiveEvent("audio_out", audio=base64.b64decode(event["delta"], validate=True))
            elif kind in {"session.input_transcript.delta", "session.output_transcript.delta"}:
                who = "in" if kind == "session.input_transcript.delta" else "out"
                caption = captions[who]
                first = not caption.text
                previous = caption.add(event)
                if previous:
                    yield LiveEvent("transcript_" + who, text=previous, final=True)
                if who == "in" and (first or previous):
                    yield LiveEvent("activity", active=True)
                if caption.text:
                    yield LiveEvent("transcript_" + who, text=event["delta"])
            elif identifier := client_delegation(event):
                # A delegation contains timing metadata, never a trusted command.
                note = context_event("No action was run. The user must review a draft in the app.",
                                     identifier, spoken=False)
                await self.ws.send(json.dumps(note))
            elif kind in {"error", "session.closed"}:
                self.started = False
                yield LiveEvent("closed")
                return

    async def close(self):
        if not self.ws:
            return
        if self.started:
            self.started = False
            with suppress(Exception):
                async with asyncio.timeout(1.5):
                    await self.ws.send(json.dumps({"type": "session.close"}))
                    while json.loads(await self.ws.recv()).get("type") != "session.closed":
                        pass
        await self.ws.close()


def create(model, config, *, voice="marin", speak=False, silence_ms=None):
    if model and model != MODEL:
        raise ProviderError("Unsupported GPT-Live model.")
    return GPTLiveBackend(config.api_key("openai"), voice=voice, speak=speak)
