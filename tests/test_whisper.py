"""Local whisper.cpp and compatible transcription with synthetic PCM and HTTP."""
import asyncio
import io
import wave

import httpx
import pytest

from freefall.audio import stt
from freefall.config import Config
from freefall.providers.base import ProviderError


def local_transcription(monkeypatch, handler):
    def forbidden(*args):
        pytest.fail("Local transcription must not look up an API key or use the proxy-aware HTTP pool")

    clients = []
    async_client = httpx.AsyncClient

    def local_client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        clients.append(async_client(**kwargs, transport=httpx.MockTransport(handler)))
        return clients[-1]

    monkeypatch.setattr(stt, "client", forbidden)
    monkeypatch.setattr(Config, "api_key", forbidden)
    monkeypatch.setattr(httpx, "AsyncClient", local_client)
    adapter = stt.make_stt(stt.DEFAULT_WHISPER_STT, Config())
    assert adapter.name == "whisper:local"
    try:
        return asyncio.run(adapter.transcribe(b"\x00\x01" * 240, 24_000))
    finally:
        assert len(clients) == 1 and clients[0].is_closed


@pytest.mark.parametrize("base", [None, "http://localhost:9000/", "http://[::1]:8080", "https://127.0.0.1"])
def test_whisper_receives_only_local_mono_wav(monkeypatch, base):
    if base:
        monkeypatch.setenv("FREEFALL_WHISPER_BASE_URL", base)
    else:
        monkeypatch.delenv("FREEFALL_WHISPER_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == (base or "http://127.0.0.1:8080").rstrip("/") + "/inference"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert b'name="language"\r\n\r\nauto' in request.content
        assert b'name="response_format"\r\n\r\njson' in request.content
        assert b'name="file"; filename="audio.wav"' in request.content
        with wave.open(io.BytesIO(request.content[request.content.index(b"RIFF"):])) as audio:
            assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16_000, 1, 2)
            assert audio.readframes(161) == b"\x00\x01" * 160
        return httpx.Response(200, json={"text": " Pokaż pulpit.\n"})

    assert local_transcription(monkeypatch, handle) == "Pokaż pulpit."


@pytest.mark.parametrize("url", [
    "https://speech.example", "http://127.0.0.2:8080", "http://localhost.example",
    "http://localhost@external.example", "http://user:private@localhost",
    "http://[::1]/private", "http://localhost#private", "http://localhost?private",
    "http://127.0.0.1:65536", "http://localhost:0", "file://localhost",
])
def test_whisper_refuses_non_loopback_and_malformed_origins(monkeypatch, url):
    monkeypatch.setenv("FREEFALL_WHISPER_BASE_URL", url)
    with pytest.raises(ValueError, match="loopback") as exc:
        stt.make_stt("whisper:local", Config())
    assert "private" not in str(exc.value)


def test_local_audio_cannot_follow_a_redirect(monkeypatch):
    monkeypatch.delenv("FREEFALL_WHISPER_BASE_URL", raising=False)
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(307, headers={"location": "https://external.example/inference"})

    with pytest.raises(ProviderError, match="307"):
        local_transcription(monkeypatch, handle)
    assert len(requests) == 1


@pytest.mark.parametrize("vendor", ["openai", "whisper"])
@pytest.mark.parametrize("failure", ["connect", "http", "json", "api", "type"])
def test_transcription_errors_do_not_echo_data(monkeypatch, vendor, failure):
    private = "secret-token private-transcript audio-bytes"
    monkeypatch.delenv("FREEFALL_WHISPER_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "secret-token")

    def handle(request):
        if failure == "connect":
            raise httpx.ConnectError(private)
        if failure == "http":
            return httpx.Response(400, text=private)
        if failure == "json":
            return httpx.Response(200, text=private)
        if failure == "api":
            return httpx.Response(200, json={"text": "untrusted", "error": private})
        return httpx.Response(200, json={"text": [private]})

    async def cloud():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            monkeypatch.setattr(stt, "client", lambda base: client)
            await stt.make_stt("openai:test", Config()).transcribe(b"\x00\x01", 16_000)

    with pytest.raises(ProviderError, match="STT") as exc:
        if vendor == "whisper":
            local_transcription(monkeypatch, handle)
        else:
            asyncio.run(cloud())
    assert not any(token in str(exc.value) for token in private.split())
