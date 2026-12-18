"""Pluggable speech-to-text. Specs:

  openai:<model>      OpenAI /v1/audio/transcriptions (e.g. gpt-4o-mini-transcribe)
  openrouter:<model>  OpenRouter JSON transcription (e.g. elevenlabs/scribe-v2)
  groq:<model>        any OpenAI-compatible transcription endpoint via base_urls
  whisper:local       local whisper.cpp server (/inference)
  fake:<text>         returns fixed text (tests)
"""
from __future__ import annotations

import base64
import io
import re
import time
import wave
from typing import Protocol

import httpx

from ..config import Config, split_spec
from ..providers._http import client
from ..providers.base import ProviderError
from .sources import resample

DEFAULT_OPENROUTER_STT = "openrouter:elevenlabs/scribe-v2"
DEFAULT_WHISPER_STT = "whisper:local"


class STT(Protocol):
    name: str

    async def transcribe(self, pcm: bytes, rate: int) -> str: ...


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _transcript(resp: httpx.Response, service: str) -> str:
    """Keep server diagnostics, account data and recorded audio out of errors."""
    if not resp.is_success:
        raise ProviderError(f"{service} STT returned HTTP {resp.status_code}.")
    try:
        result = resp.json()
    except ValueError:
        raise ProviderError(f"Invalid {service} STT response.") from None
    if not isinstance(result, dict) or result.get("error") is not None or not isinstance(result.get("text"), str):
        raise ProviderError(f"Invalid {service} STT response.")
    return result["text"].strip()


class LocalWhisperTranscription:
    """Only submit audio to a local whisper.cpp server, without ambient proxies or credentials."""

    name = DEFAULT_WHISPER_STT

    def __init__(self, base_url: str):
        origin = re.fullmatch(
            r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::([1-9][0-9]{0,4}))?/?",
            base_url, flags=re.ASCII | re.IGNORECASE,
        )
        if not origin or (origin[1] is not None and int(origin[1]) > 65535):
            raise ValueError("FREEFALL_WHISPER_BASE_URL must be a loopback HTTP(S) origin, e.g. http://127.0.0.1:8080.")
        self.base_url = base_url.rstrip("/")
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        # whisper.cpp expects mono PCM16 at 16 kHz, including for 24 kHz voice sessions.
        wav = pcm_to_wav(resample(pcm, rate, 16_000), 16_000)
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as local:
                resp = await local.post(
                    f"{self.base_url}/inference",
                    data={"language": "auto", "response_format": "json"},
                    files={"file": ("audio.wav", wav, "audio/wav")},
                    timeout=httpx.Timeout(30.0, connect=3.0),
                )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ProviderError(
                f"Local Whisper STT failed ({type(exc).__name__}). Check the whisper.cpp server."
            ) from None
        finally:
            self.last_ms = (time.perf_counter() - t0) * 1000
        return _transcript(resp, "Local Whisper")


KEYLESS_VENDORS = {"openai-compatible"}


class OpenAITranscription:
    def __init__(self, model: str, api_key: str | None, base_url: str, vendor: str = "openai"):
        self.model = model
        self.vendor = vendor
        self.name = f"{vendor}:{model}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if not self._key and self.vendor not in KEYLESS_VENDORS:
            raise ProviderError("OpenAI-compatible STT requires an API key.")
        headers = {"authorization": f"Bearer {self._key}"} if self._key else {}
        t0 = time.perf_counter()
        try:
            resp = await client(self.base_url).post(
                f"{self.base_url}/audio/transcriptions",
                headers=headers,
                data={"model": self.model, "response_format": "json"},
                files={"file": ("audio.wav", pcm_to_wav(pcm, rate), "audio/wav")},
                timeout=httpx.Timeout(30.0),
            )
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise ProviderError(f"OpenAI-compatible STT connection failed ({type(exc).__name__}).") from None
        finally:
            self.last_ms = (time.perf_counter() - t0) * 1000
        return _transcript(resp, "OpenAI-compatible")


class OpenRouterTranscription(OpenAITranscription):
    """Send an inline WAV. Leave language detection to the transcription model."""

    def __init__(self, model: str, api_key: str | None, base_url: str):
        if not model:
            raise ValueError(f"OpenRouter STT requires a model, e.g. {DEFAULT_OPENROUTER_STT}")
        super().__init__(model, api_key, base_url, vendor="openrouter")

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        from ..providers.openrouter import APP_TITLE, _authorization

        headers = {"authorization": _authorization(self._key), "x-title": APP_TITLE}
        data = base64.b64encode(pcm_to_wav(pcm, rate)).decode("ascii")
        t0 = time.perf_counter()
        try:
            resp = await client(self.base_url).post(
                f"{self.base_url}/audio/transcriptions",
                headers=headers,
                json={"model": self.model, "input_audio": {"data": data, "format": "wav"}},
                timeout=httpx.Timeout(30.0),
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ProviderError(f"OpenRouter STT connection failed ({type(exc).__name__}).") from None
        finally:
            self.last_ms = (time.perf_counter() - t0) * 1000
        return _transcript(resp, "OpenRouter")


class SpeechOff(RuntimeError):
    """Push-to-talk disabled when no local or named speech model is configured."""


class OffSTT:
    name = "off"

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        raise SpeechOff("Push to talk is off: choose a speech provider first.")


class FakeSTT:
    def __init__(self, text: str = ""):
        self.text = text
        self.name = "fake"
        self.calls = 0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        self.calls += 1
        # Partial transcripts grow with audio length, like a real recognizer.
        words = self.text.split()
        secs = len(pcm) / 2 / rate
        n = max(1, min(len(words), int(secs * 3)))
        return " ".join(words[:n])


def make_stt(spec: str, config: Config) -> STT:
    vendor, model = split_spec(spec)
    if vendor == "fake":
        return FakeSTT(model)
    if vendor == "off":
        return OffSTT()
    if vendor == "whisper":
        if model != "local":
            raise ValueError(f"Use {DEFAULT_WHISPER_STT} with a local whisper.cpp server.")
        return LocalWhisperTranscription(config.base_url(vendor) or "http://127.0.0.1:8080")
    if vendor == "openrouter":
        return OpenRouterTranscription(model, config.api_key(vendor), config.base_url(vendor))
    if vendor in {"openai", "groq", "openai-compatible"}:
        return OpenAITranscription(model, config.api_key(vendor), config.base_url(vendor), vendor)
    raise ValueError(f"unknown STT {spec!r}")
