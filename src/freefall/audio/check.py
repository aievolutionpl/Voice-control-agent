"""Local microphone check. Only level readings leave this module."""
from __future__ import annotations

import asyncio
from collections import deque
from typing import Callable

from ..safety import KillSwitch
from .vad import rms_dbfs

_DURATION = 4.0
_STOPPED = "Microphone test stopped."


async def check_microphone(stop: KillSwitch, emit: Callable[[str, str], None]) -> str:
    """Check the default input without recording to disk or transcribing audio."""
    emit("level", "0")
    if stop.stopped:
        return _STOPPED
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        return "Audio support unavailable. Install the voice extra and PortAudio."

    # Never build a recording if the event loop is busy. PortAudio reuses its
    # buffers, so copy only a few recent blocks and calculate levels off-thread.
    blocks: deque[bytes] = deque(maxlen=4)

    def record(data, frames, timing, status):
        if not stop.stopped and frames:
            blocks.append(bytes(data))

    try:
        device = sd.query_devices(kind="input")
        if not device["max_input_channels"]:
            return "No microphone found. Select a default input in sound settings."
        # Match Realtime's preferred rate and USB device fallback.
        rate = 24_000
        try:
            sd.check_input_settings(channels=1, dtype="int16", samplerate=rate)
        except sd.PortAudioError:
            rate = int(device["default_samplerate"])
    except Exception:
        return "No microphone found. Select a default input in sound settings."

    if stop.stopped:
        return _STOPPED
    last_block = None
    audible = loud = 0
    try:
        with sd.RawInputStream(channels=1, dtype="int16", samplerate=rate,
                               blocksize=rate // 25, callback=record):
            clock = asyncio.get_running_loop().time
            deadline = clock() + _DURATION
            while not stop.stopped and clock() < deadline:
                peak = -120.0
                for _ in range(len(blocks)):
                    db = rms_dbfs(blocks.popleft())
                    peak = max(peak, db)
                    last_block = clock()
                    audible += db > -45
                    loud += db > -2
                if last_block is not None:
                    emit("level", str(max(0, min(100, round((peak + 60) * 100 / 60)))))
                await asyncio.sleep(0.04)
    except Exception:
        # Driver errors can contain device identifiers and system paths.
        return "Cannot open the microphone. Check microphone access and close other audio apps."
    finally:
        blocks.clear()
        emit("level", "0")

    if stop.stopped:
        return _STOPPED
    if last_block is None or deadline - last_block > 1:
        return "No audio received. Check microphone access and reconnect the device."
    # Require at least 120 ms of signal so a single click cannot pass the test.
    if loud >= 3:
        return "Input is too loud. Lower the microphone level and try again."
    if audible < 3:
        return "No clear sound detected. Unmute the microphone or increase its input level."
    return "Microphone ready. Sound detected."
