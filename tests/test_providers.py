import asyncio
import json

import httpx
import pytest

from freefall.config import Config, load_config, split_spec
from freefall.decide import get_decider
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.types import Frame

FRAME = Frame(b"jpg", 4, 2, 0.0)
MSGS = [Message("system", "sys"), Message("user", "do it")]


def sse(events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        c = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return seen

    return install


def collect(provider, images=(FRAME,)):
    async def go():
        return [c async for c in provider.stream(MSGS, images=images, max_tokens=50)]

    return asyncio.run(go())


def cfg_with(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


def test_anthropic_stream(mock, monkeypatch):
    seen = mock(lambda r: sse([
        {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 1 "}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "2\n"}},
        {"type": "message_delta", "usage": {"output_tokens": 4}},
        {"type": "message_stop"},
    ]))
    p = get_provider("anthropic:claude-haiku-5-5", cfg_with(monkeypatch, ANTHROPIC_API_KEY="k"))
    assert "".join(collect(p)) == "click 1 2\n"
    body = json.loads(seen[0].content)
    assert seen[0].headers["x-api-key"] == "k"
    assert body["system"] == "sys" and body["stream"] is True
    assert body["messages"][0]["content"][0]["type"] == "image"
    assert p.timing.input_tokens == 12 and p.timing.first_token_at is not None


def test_gemini_stream(mock, monkeypatch):
    seen = mock(lambda r: sse([
        {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "press return\n"}]}}]},
        {"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3}},
    ]))
    p = get_provider("gemini:gemini-3.1-flash-lite", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    assert collect(p) == ["press return\n"]
    req = seen[0]
    assert req.url.path.endswith(":streamGenerateContent") and req.headers["x-goog-api-key"] == "g"
    body = json.loads(req.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"
    assert "inline_data" in body["contents"][0]["parts"][0]
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}


def test_openrouter_and_compatible(mock, monkeypatch):
    seen = mock(lambda r: sse([
        {"choices": [{"delta": {"content": "wait 5"}}]},
        {"choices": [{"delta": {"content": "\n"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 2}},
    ]))
    cfg = cfg_with(monkeypatch, OPENROUTER_API_KEY="o")
    p = get_provider("openrouter:any/model-id:free", cfg)
    assert p.model == "any/model-id:free"
    assert "".join(collect(p)) == "wait 5\n"
    body = json.loads(seen[0].content)
    assert seen[0].url.host == "openrouter.ai" and seen[0].headers["authorization"] == "Bearer o"
    assert seen[0].headers["X-Title"] == "Voice-control-agent"
    assert body["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert body["reasoning"] == {"enabled": False}
    local = get_provider("ollama:llava", cfg)
    collect(local, images=())
    assert seen[1].url.host == "localhost" and seen[1].url.port == 11434
    assert "authorization" not in seen[1].headers


def test_http_error_is_sanitized(mock, monkeypatch):
    mock(lambda r: httpx.Response(404, json={"error": {"message": "model gone", "code": 404}, "user_id": "user_secret"}))
    p = get_provider("openrouter:x/y", cfg_with(monkeypatch, OPENROUTER_API_KEY="test-token"))
    with pytest.raises(ProviderError) as e:
        collect(p)
    assert "model gone" in str(e.value) and "user_secret" not in str(e.value)


def test_missing_key_errors_without_network(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    p = get_provider("anthropic:x", Config())
    with pytest.raises(ProviderError):
        collect(p)


def test_registry_and_config(monkeypatch, tmp_path):
    assert split_spec("openrouter:a/b:free") == ("openrouter", "a/b:free")
    with pytest.raises(ValueError):
        get_provider("nope:x")
    with pytest.raises(ValueError):
        get_provider("anthropic")
    assert get_decider("local").name == "local"
    assert get_decider("fake").name == "fake"
    monkeypatch.setenv("MY_CLAUDE", "secret-value-123")
    toml = tmp_path / "c.toml"
    toml.write_text('provider = "anthropic:m"\nmax_turns = 9\n[keys]\nanthropic = "MY_CLAUDE"\n')
    cfg = load_config(toml)
    assert cfg.provider == "anthropic:m" and cfg.max_turns == 9
    assert cfg.api_key("anthropic") == "secret-value-123" and cfg.api_key_source("anthropic") == "MY_CLAUDE"
    assert "secret-value-123" not in json.dumps(cfg.public_dict())
    monkeypatch.setenv("FREEFALL_MAX_TURNS", "4")
    assert load_config(toml).max_turns == 4


def test_gemini_thinking_defaults_and_400_retry(mock, monkeypatch):
    from freefall.providers.gemini import default_thinking

    assert default_thinking("gemini-2.5-flash") == {"thinkingBudget": 0}
    assert default_thinking("gemini-3.5-flash-lite") == {"thinkingLevel": "minimal"}
    assert default_thinking("gemini-3-pro") is None

    def handler(request):
        body = json.loads(request.content)
        if "thinkingConfig" in body["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": "Request contains an invalid argument."}})
        return sse([{"candidates": [{"content": {"parts": [{"text": "wait 1\n"}]}}]}])

    seen = mock(handler)
    p = get_provider("gemini:gemini-3.5-flash-lite", cfg_with(monkeypatch, GEMINI_API_KEY="g"))
    assert collect(p) == ["wait 1\n"]
    assert len(seen) == 2 and p.thinking is None


def test_openrouter_preflight_without_model_or_images(mock):
    from freefall.providers.openrouter import check_key, list_models

    vision = {"id": "test/vision:free", "architecture": {
        "input_modalities": ["text", "image"], "output_modalities": ["text"]}}
    rows = [vision, {"id": "test/text", "architecture": {
        "input_modalities": ["text"], "output_modalities": ["text"]}},
        {"id": "test/painter", "architecture": {
            "input_modalities": ["text", "image"], "output_modalities": ["image"]}},
        {"id": "test/unknown"}, {"no_id": "invalid"}, None]

    def respond(request):
        data = {"label": "unneeded private label"} if request.url.path.endswith("/key") else rows
        return httpx.Response(200, json={"data": data})

    seen = mock(respond)
    base = "https://router.example/api/v1/"
    assert asyncio.run(check_key("  test-token\n", base)) is None
    assert asyncio.run(list_models(base, vision_only=True)) == [vision]
    assert [r.url.path for r in seen] == ["/api/v1/key", "/api/v1/models"]
    assert seen[0].headers["authorization"] == "Bearer test-token"
    assert "authorization" not in seen[1].headers
    assert all(r.method == "GET" and not r.content and r.url.host == "router.example" for r in seen)


def test_openrouter_rejects_bad_credentials_without_leaking_keys(mock):
    from freefall.providers.openrouter import check_key

    seen = mock(lambda _: httpx.Response(401, json={"error": {"message": "test-token expired"}}))
    for value in (None, " ", "test-token\nother", "Bearer test-token"):
        with pytest.raises(ProviderError) as err:
            asyncio.run(check_key(value))
        assert "test-token" not in str(err.value)
    assert not seen
    with pytest.raises(ProviderError, match="401") as err:
        asyncio.run(check_key("test-token"))
    assert "test-token" not in str(err.value)


@pytest.mark.parametrize("body,expected", [
    (': OPENROUTER PROCESSING\n\ndata: [DONE]\n', "no text"),
    ('data: {"choices":[{"delta":{"reasoning":"wait 100"}}]}\n\ndata: [DONE]\n', "no text"),
    ('data: {"choices":[{"delta":{"content":"click 2 3"}}]}\n', "Incomplete"),
    ('data: {corrupt}\n\ndata: [DONE]\n', "Malformed"),
    ('data: {"choices":[{"finish_reason":"error","error":{"message":"failed"}}]}\n', "failed"),
    ('data: {"choices":[{"finish_reason":"content_filter"}]}\n', "content_filter"),
    ('data: {"choices":[{"finish_reason":"length"}]}\n', "length"),
])
def test_openrouter_bad_stream_does_not_finish_normally(mock, monkeypatch, body, expected):
    seen = mock(lambda _: httpx.Response(200, text=body))
    p = get_provider("openrouter:test/model", cfg_with(monkeypatch, OPENROUTER_API_KEY="test-token"))
    with pytest.raises(ProviderError, match=expected):
        collect(p)
    assert len(seen) == 1  # never replay a stream that may have already dispatched actions


@pytest.mark.parametrize("status", [200, 403])
def test_openrouter_redacts_echoed_credentials(mock, monkeypatch, status):
    payload = {"error": {"message": "Rejected test-token", "metadata": {"raw": "sensitive"}}}
    mock(lambda _: sse([payload]) if status == 200 else httpx.Response(status, json=payload))
    p = get_provider("openrouter:test/model", cfg_with(monkeypatch, OPENROUTER_API_KEY="test-token"))
    with pytest.raises(ProviderError, match="Rejected") as err:
        collect(p)
    assert "test-token" not in str(err.value) and "sensitive" not in str(err.value)


def test_compatible_nonstreaming_agent_and_scoped_key(mock, monkeypatch):
    cfg = cfg_with(monkeypatch, OPENAI_COMPATIBLE_API_KEY="agent-token",
                   FREEFALL_OPENAI_COMPATIBLE_BASE_URL="https://agent.example/v1/")
    seen = mock(lambda _: httpx.Response(200, json={
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"content": "wait 10\n"}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 4},
    }))
    agent = get_provider("openai-compatible:vision-agent", cfg)
    assert collect(agent) == ["wait 10\n"]
    assert agent.timing.input_tokens == 12 and agent.timing.output_tokens == 4
    assert str(seen[0].url) == "https://agent.example/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer agent-token"
    for vendor in ("ollama", "lmstudio", "vllm"):
        assert "authorization" not in get_provider(f"{vendor}:vision", cfg).headers()
    cfg.set_key_env("ollama", "MY_OLLAMA_KEY")
    monkeypatch.setenv("MY_OLLAMA_KEY", "local-token")
    assert get_provider("ollama:vision", cfg).headers()["authorization"] == "Bearer local-token"
