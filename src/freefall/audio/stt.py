"""Pluggable speech-to-text. Specs:

  openai:<model>      OpenAI /v1/audio/transcriptions (e.g. gpt-4o-mini-transcribe)
  openrouter:<model>  OpenRouter JSON transcription (e.g. elevenlabs/scribe-v2)
  groq:<model>        any OpenAI-compatible transcription endpoint via base_urls
  fake:<text>         returns fixed text (tests)
"""
from __future__ import annotations

import base64
import io
import time
import wave
from typing import Protocol

import httpx

from ..config import Config, split_spec
from ..providers._http import client
from ..providers.base import ProviderError

DEFAULT_OPENROUTER_STT = "openrouter:elevenlabs/scribe-v2"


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


class OpenAITranscription:
    def __init__(self, model: str, api_key: str | None, base_url: str, vendor: str = "openai"):
        self.model = model
        self.name = f"{vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if not self._key:
            raise RuntimeError(f"no API key for STT {self.name}")
        t0 = time.perf_counter()
        resp = await client(self.base_url).post(
            f"{self.base_url}/audio/transcriptions",
            headers={"authorization": f"Bearer {self._key}"},
            data={"model": self.model, "response_format": "json"},
            files={"file": ("audio.wav", pcm_to_wav(pcm, rate), "audio/wav")},
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {resp.text[:200]}")
        return (resp.json().get("text") or "").strip()


class OpenRouterTranscription(OpenAITranscription):
    """Send an inline WAV. Leave language detection to the transcription model."""

    def __init__(self, model: str, api_key: str | None, base_url: str):
        if not model:
            raise ValueError(f"OpenRouter STT requires a model, e.g. {DEFAULT_OPENROUTER_STT}")
        super().__init__(model, api_key, base_url.rstrip("/"), vendor="openrouter")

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
        # Responses and request diagnostics can contain audio, secrets or account data.
        if not resp.is_success:
            raise ProviderError(f"OpenRouter STT returned HTTP {resp.status_code}.")
        try:
            result = resp.json()
        except ValueError:
            raise ProviderError("Invalid OpenRouter STT response.") from None
        if not isinstance(result, dict) or result.get("error") is not None or not isinstance(result.get("text"), str):
            raise ProviderError("Invalid OpenRouter STT response.")
        return result["text"].strip()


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
    if vendor == "openrouter":
        return OpenRouterTranscription(model, config.api_key(vendor), config.base_url(vendor))
    if vendor in {"openai", "groq", "openai-compatible"}:
        return OpenAITranscription(model, config.api_key(vendor), config.base_url(vendor), vendor)
    raise ValueError(f"unknown STT {spec!r}")
