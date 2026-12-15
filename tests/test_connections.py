"""Desktop connection, decision and interruption tests without real input."""
import asyncio

import pytest

from freefall import cli, connections
from freefall.commands import Command, parse_line
from freefall.connections import DesktopConfig, agent_endpoint, openrouter_diagnostics
from freefall.providers import get_provider
from freefall.providers.base import ProviderError
from freefall.safety import SafetyGate


@pytest.mark.parametrize("address", [
    "http://agent.example/v1", "https://key@agent.example/v1", "file:///test",
    "https://host/v1?key=test", "https://host/v1/chat/completions", "https://host:99999",
])
def test_custom_endpoint_fails_before_capture(address):
    with pytest.raises(ValueError):
        agent_endpoint(address)


def test_custom_agent_does_not_inherit_other_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "environment-secret")
    monkeypatch.setenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", "https://other.invalid")
    cfg = DesktopConfig("openai-compatible:custom", "", 0, endpoint="http://127.0.0.1:8000/v1/")
    provider = get_provider(cfg.provider, cfg)
    assert provider.base_url == "http://127.0.0.1:8000/v1"
    assert "authorization" not in provider.headers()
    cfg = DesktopConfig("openai-compatible:custom", "typed-secret", 0, endpoint="https://agent.example/v1")
    assert get_provider(cfg.provider, cfg).headers()["authorization"] == "Bearer typed-secret"
    assert "typed-secret" not in repr(cfg.public_dict())


def test_jf_key_is_separate_and_demo_remains_offline(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    cfg = DesktopConfig("openrouter:test", "model-secret", 1, decider="jf", jf_key="decision-secret")
    assert cli._vendor_has_key(cfg, "jf")
    assert cfg.api_key("typesafe") == "decision-secret"
    assert cfg.api_key("openrouter") == "model-secret"
    assert "secret" not in str(cfg.public_dict())
    assert DesktopConfig("fake:demo", "", 1, decider="jf").decider == "local"
    model = DesktopConfig("openrouter:test", "model-secret", 1, decider="structured")
    assert model.decider == "structured:openrouter:test"


def test_router_check_uses_only_metadata_and_filters_batch(monkeypatch, capsys):
    calls = []

    async def key(token, base):
        assert token == "sample-token"
        calls.append("key")

    async def models(base, vision_only):
        assert vision_only
        calls.append("models")
        return [{"id": "test/model"}, {"id": "test/model:batch"}]

    monkeypatch.setattr(connections, "list_models", models)
    monkeypatch.setattr(connections, "check_key", key)
    monkeypatch.setattr(cli, "_perm_checks", lambda: pytest.fail("desktop access"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert asyncio.run(openrouter_diagnostics(DesktopConfig("openrouter:test", "", 1))) == (False, ["test/model"])
    monkeypatch.setenv("OPENROUTER_API_KEY", "sample-token")
    assert cli.main(["doctor", "--openrouter"]) == 0
    output = capsys.readouterr().out
    assert "key: valid" in output and "sample-token" not in output
    assert calls == ["models", "key", "models"]


def test_catalog_is_closed_on_provider_failure(monkeypatch):
    closed = []

    async def close():
        closed.append(True)

    async def fail(*args):
        raise ProviderError("key rejected")

    monkeypatch.setattr(connections, "check_key", fail)
    monkeypatch.setattr(connections, "aclose_all", close)
    with pytest.raises(ProviderError, match="rejected"):
        asyncio.run(openrouter_diagnostics(DesktopConfig("openrouter:test", "sample", 1)))
    assert closed == [True]


def test_windows_persistent_holds_and_control_characters():
    gate = SafetyGate(windows=True, mode="off")
    for line in ("hold shift", "hold mouse"):
        assert gate.rule_check(parse_line(line)).action == "deny"
    for char in "\t\n\r\x00\x1b":
        cmd = Command("type", {"text": "a" + char + "b"}, raw="type")
        assert gate.rule_check(cmd).action == ("confirm" if char in "\t\n\r" else "deny")
