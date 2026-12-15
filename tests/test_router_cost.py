"""Use only synthetic OpenRouter responses. A rejected request must never go out."""
import asyncio
import json

import httpx
import pytest

from freefall.config import Config
from freefall.providers import Message, ProviderError, _http, get_provider
from freefall.providers.openrouter import OpenRouterProvider

MESSAGES = [Message("user", "test")]


def _mock(monkeypatch, *responses):
    seen = []

    def handle(request):
        seen.append(request)
        return responses[len(seen) - 1]

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(_http, "client", lambda *args: client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-credential")
    return seen


def _stream(*reports):
    events = [{"choices": [{"delta": {"content": "wait 5"}}]}]
    events.extend({"choices": [], "usage": report} for report in reports)
    data = "".join(f"data: {json.dumps(item)}\n\n" for item in events)
    return httpx.Response(200, text=data + "data: [DONE]\n\n")


def _collect(provider):
    async def run():
        return [s async for s in provider.stream(MESSAGES)]

    return asyncio.run(run())


def test_reported_cost_is_cumulative_per_instance_and_only_stops_next_request(monkeypatch):
    first = {"cost": 0.1, "prompt_tokens": 70, "completion_tokens": 11}
    second = httpx.Response(200, json={
        "choices": [{"message": {"content": "done"}}],
        "usage": {"cost": 0.2, "prompt_tokens": 120, "completion_tokens": 1},
    })
    seen = _mock(monkeypatch, _stream(first, first), second, _stream(first))
    cfg = Config(router_budget_usd=0.3)
    planner = get_provider("openrouter:test/model", cfg)
    assert _collect(planner) == ["wait 5"]
    assert _collect(planner) == ["done"]
    with pytest.raises(ProviderError, match="budget reached"):
        _collect(planner)
    assert len(seen) == 2
    summary = planner.usage_summary()
    assert "planner only" in summary and "2 requests" in summary
    assert "190 input, 12 output" in summary and "$0.30000000 reported" in summary
    assert "\n" not in summary and "test-credential" not in summary
    assert _collect(get_provider("openrouter:test/model", cfg)) == ["wait 5"]


@pytest.mark.parametrize("report", [None, {}, {"cost": True}, {"cost": -1}, {"cost": float("inf")},
                                   {"cost": "not a price"}, {"cost": float("nan")}])
def test_missing_or_invalid_cost_is_not_treated_as_free(monkeypatch, report):
    seen = _mock(monkeypatch, _stream(report))
    planner = get_provider("openrouter:test/model", Config(router_budget_usd=0.01))
    assert _collect(planner) == ["wait 5"]
    with pytest.raises(ProviderError, match="cost is unknown"):
        _collect(planner)
    assert len(seen) == 1 and "cost unavailable" in planner.usage_summary()


def test_explicit_free_and_one_request_overshoot(monkeypatch):
    seen = _mock(monkeypatch, _stream({"cost": 0}), _stream({"cost": 2}))
    planner = get_provider("openrouter:test/model", Config(router_budget_usd=0.01))
    assert _collect(planner) == _collect(planner) == ["wait 5"]
    assert "$2.00000000" in planner.usage_summary()
    with pytest.raises(ProviderError, match="budget reached"):
        _collect(planner)
    assert len(seen) == 2


def test_zero_budget_accepts_unpriced_requests_and_flags_partial_totals(monkeypatch):
    seen = _mock(monkeypatch, _stream(), _stream({"cost": 0.02}))
    planner = get_provider("openrouter:test/model", Config())
    _collect(planner)
    _collect(planner)
    assert len(seen) == 2 and "partial" in planner.usage_summary()


def test_cancel_before_final_usage_never_reopens_budget(monkeypatch):
    seen = _mock(monkeypatch, _stream({"cost": 0}))
    planner = get_provider("openrouter:test/model", Config(router_budget_usd=1))

    async def interrupt():
        stream = planner.stream(MESSAGES)
        assert await anext(stream) == "wait 5"
        await stream.aclose()

    asyncio.run(interrupt())
    with pytest.raises(ProviderError, match="cost is unknown"):
        _collect(planner)
    assert len(seen) == 1


@pytest.mark.parametrize("model", [
    "openai/gpt-6-luna", "openai/gpt-6.3-astra", "openai/gpt-6.2-sol-pro:free",
    "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5",
])
def test_reasoning_families_use_supported_options(model):
    payload = OpenRouterProvider(model, None, "").payload(MESSAGES, (), 100)
    assert "temperature" not in payload and payload["reasoning"] == {"effort": "low"}


def test_other_models_and_compatible_servers_are_unchanged():
    payload = OpenRouterProvider("other/model", None, "").payload(MESSAGES, (), 100)
    assert payload["temperature"] == 0.2 and payload["reasoning"] == {"enabled": False}
    provider = get_provider("ollama:openai/gpt-6.3-astra", Config(router_budget_usd=0.2))
    local = provider.payload(MESSAGES, (), 100)
    assert local["temperature"] == 0.2 and "reasoning" not in local
