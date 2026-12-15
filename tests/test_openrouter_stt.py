"""Offline OpenRouter dictation with synthetic PCM and no real microphone."""
import asyncio
import base64
import io
import json
import wave

import httpx
import pytest

from freefall.audio import stt
from freefall.config import Config
from freefall.providers.base import ProviderError


def transcribe(monkeypatch, handler):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            monkeypatch.setattr(stt, "client", lambda base: http)
            adapter = stt.make_stt(stt.DEFAULT_OPENROUTER_STT, Config())
            assert adapter.name == "openrouter:elevenlabs/scribe-v2"
            return await adapter.transcribe(b"\x00\x00\x12\x34", 24000)

    return asyncio.run(run())


def test_openrouter_inline_wav(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", " test-token ")
    monkeypatch.setenv("OPENAI_API_KEY", "other-service")
    monkeypatch.setenv("FREEFALL_OPENROUTER_BASE_URL", "https://router.example/v1/")

    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == "https://router.example/v1/audio/transcriptions"
        assert request.headers["authorization"] == "Bearer test-token"
        assert request.headers["content-type"] == "application/json"
        body = json.loads(request.content)
        assert body["model"] == "elevenlabs/scribe-v2"
        assert body["input_audio"]["format"] == "wav"
        wav = base64.b64decode(body["input_audio"]["data"], validate=True)
        with wave.open(io.BytesIO(wav)) as stream:
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, 24000)
            assert stream.readframes(2) == b"\x00\x00\x12\x34"
        return httpx.Response(200, json={"text": "  Otwórz okno.  "})

    assert transcribe(monkeypatch, respond) == "Otwórz okno."


def test_openrouter_requires_its_own_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "other-service")
    with pytest.raises(ProviderError, match="OPENROUTER_API_KEY"):
        transcribe(monkeypatch, lambda _: pytest.fail("No request expected"))


@pytest.mark.parametrize("failure", ["timeout", "http", "json", "api", "type"])
def test_openrouter_transcription_errors_are_private(monkeypatch, failure):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-token")
    private = "test-token private-account private-audio"

    def respond(request):
        if failure == "timeout":
            raise httpx.ReadTimeout(private)
        if failure == "http":
            return httpx.Response(401, text=private)
        if failure == "json":
            return httpx.Response(200, text=private)
        if failure == "api":
            return httpx.Response(200, json={"error": private, "text": "untrusted"})
        return httpx.Response(200, json={"text": [private]})

    with pytest.raises(ProviderError, match="OpenRouter STT") as error:
        transcribe(monkeypatch, respond)
    assert all(value not in str(error.value) for value in private.split())
