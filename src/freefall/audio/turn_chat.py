"""Hands-free, turn-based voice chat with Windows speech playback and no desktop tools."""
from __future__ import annotations

import asyncio
import threading
from collections import deque
from contextlib import aclosing
from typing import Callable

from ..config import Config, split_spec
from ..providers import Message, get_provider
from ..providers._http import aclose_all
from ..safety import KillSwitch
from .sources import mic_chunks
from .stt import make_stt
from .vad import EnergyVAD

_SYSTEM = Message("system", "Reply in one or two sentences in the user's spoken language, in plain text suitable "
                  "for reading aloud. You cannot see the screen or perform computer actions. "
                  "Never output commands or claim you performed an action.")
_MUTED = object()


async def _listen():
    """Release the input device before sending audio and before any playback."""
    vad = EnergyVAD()
    async with aclosing(mic_chunks(rate=vad.rate)) as chunks:
        async for pcm, rate in chunks:
            for event in vad.feed(pcm):
                if event.kind == "end":
                    return event.pcm, rate
    return None


async def _reply(provider, messages) -> str:
    answer = ""
    async with aclosing(provider.stream(messages, max_tokens=320)) as stream:
        async for delta in stream:
            answer += delta
            if len(answer) >= 1200:
                break
    return answer[:1200].strip()


async def _speak(text: str) -> None:
    """Keep SAPI creation, playback and cleanup on the same COM thread."""
    import pythoncom
    from win32com.client import Dispatch

    plain_async = 1 | 16  # SVSFlagsAsync | SVSFIsNotXML, including for untrusted replies
    pythoncom.CoInitialize()
    try:
        speaker = Dispatch("SAPI.SpVoice")
        try:
            speaker.Speak(text, plain_async)
            while not speaker.WaitUntilDone(0):
                await asyncio.sleep(0.03)
        except BaseException:
            speaker.Speak("", plain_async | 2)  # SVSFPurgeBeforeSpeak
            raise
        finally:
            del speaker
    finally:
        pythoncom.CoUninitialize()


async def _until_stopped(coro, stop, muted=None):
    """Interrupt even a blocked audio read or an outstanding network request."""
    work = asyncio.create_task(coro)
    try:
        while not stop.stopped and not (muted and muted.is_set()):
            if work.done():
                return work.result()
            await asyncio.wait([work], timeout=0.03)
        # Unmute can arrive while awaiting input-device cleanup.
        return None if stop.stopped else _MUTED
    finally:
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)


async def converse(cfg: Config, stop: KillSwitch, emit: Callable[[str, str], None], *,
                   muted: threading.Event | None = None) -> None:
    """Use the selected transcription and chat models. Mute discards partial speech."""
    if stop.stopped:
        return
    muted = muted or threading.Event()
    history = deque(maxlen=8)  # Four exchanges in memory, never saved to task history.
    error = "Check your conversation and transcription models."
    try:
        stt = make_stt(cfg.stt, cfg)
        provider = get_provider(cfg.provider, cfg)
        keys = [cfg.api_key(split_spec(spec)[0]) for spec in (cfg.stt, cfg.provider)]

        def redact(text):
            for key in keys:
                if key:
                    text = text.replace(key, "[redacted]")
            return text

        while not stop.stopped:
            if muted.is_set():
                emit("state", "Muted")
                while muted.is_set() and not stop.stopped:
                    await asyncio.sleep(0.03)
                continue
            error = "Check your default microphone and Windows microphone access."
            emit("state", "Listening")
            audio = await _until_stopped(_listen(), stop, muted)
            if audio is _MUTED or muted.is_set():
                continue
            if not audio or stop.stopped:
                return
            error = "Transcription failed. Check your transcription model, key and connection."
            emit("state", "Transcribing")
            transcript = await _until_stopped(stt.transcribe(*audio), stop)
            if not transcript or not transcript.strip() or stop.stopped:
                continue
            user = Message("user", redact(transcript.strip())[:2000])
            emit("user", user.content)
            error = "No reply. Check your chat model, key and connection."
            emit("state", "Thinking")
            reply = await _until_stopped(_reply(provider, [_SYSTEM, *history, user]), stop)
            if stop.stopped:
                return
            if not reply:
                emit("error", error)
                return
            answer = Message("assistant", redact(reply))
            history.extend((user, answer))
            emit("assistant", answer.content)
            error = "Playback failed. Check your Windows speech voice and speakers."
            emit("state", "Speaking")
            await _until_stopped(_speak(answer.content), stop)
    except Exception:
        # Provider exceptions may contain credentials, audio or request text.
        if not stop.stopped:
            emit("error", error)
    finally:
        await aclose_all()
