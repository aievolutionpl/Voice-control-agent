"""Offline tests for model selection, approval policy and the synthetic vision check."""
import asyncio
import base64
import io
import json

import httpx
import pytest
from PIL import Image

from freefall import cli, routing
from freefall.commands import parse_line
from freefall.config import Config
from freefall.connections import DesktopConfig
from freefall.providers import ProviderError, _http, get_provider
from freefall.safety import SafetyGate


@pytest.mark.parametrize(("task", "profile"), [
    ("Please open Notepad", "Fast"),
    ("Otwórz Notatnik", "Fast"),
    ("Show order history", "Fast"),
    ("Describe the visible buttons", "Balanced"),
    ("Open Chrome and show bookmarks", "Balanced"),
    ("Pokaż adres i nazwę", "Balanced"),
    ("Open Excel", "Precision"),
    ("Open the form then verify totals", "Precision"),
    ("Show order history and delete it", "Precision"),
    ("Wyślij wiadomość", "Precision"),
    ("Wyslij wiadomosc", "Precision"),
    ("word " * 23, "Precision"),
])
def test_auto_route_is_local_and_explainable(task, profile):
    result = routing.select_model("openrouter", task, "Auto")
    assert result.profile == profile and result.reason
    assert result.model == routing.PRESETS["openrouter"][("Fast", "Balanced", "Precision").index(profile)]


@pytest.mark.parametrize("vendor", routing.PRESETS)
def test_fixed_profiles_respect_provider_and_selected_tier(vendor):
    for profile, model in zip(routing.profiles_for(vendor)[1:-1], routing.PRESETS[vendor], strict=True):
        cfg = Config(provider=f"{vendor}:configured", decider="jf")
        result = routing.apply_profile(cfg, "Show menu", profile, available=[model])
        assert result.model == model and result.profile == profile
        assert cfg.provider == f"{vendor}:{model}" and cfg.decider == "jf"


@pytest.mark.parametrize("vendor", ("openai", "openrouter"))
def test_astra_requires_explicit_choice_and_available_catalog(vendor):
    model = ("openai/" if vendor == "openrouter" else "") + "gpt-6.3-astra"
    assert "Astra" in routing.profiles_for(vendor, [model])
    assert "Astra" not in routing.profiles_for(vendor, [model + ":batch"])
    cfg = DesktopConfig(f"{vendor}:previous", "test", 0, decider="structured")
    cfg.max_edge = 840
    with pytest.raises(ValueError, match="catalog"):
        routing.apply_profile(cfg, "Open a file", "Astra", available=[])
    assert cfg.provider == f"{vendor}:previous"
    route = routing.apply_profile(cfg, "Open a file", "Astra", available=[model])
    assert route.profile == "Astra" and route.model == model
    assert cfg.provider == f"{vendor}:{model}" and cfg.decider == "structured:" + cfg.provider
    assert cfg.max_tokens == 2048 and cfg.max_edge == 840
    for task in ("Open a file", "Read the visible title", "Compare the spreadsheets", "Delete it"):
        assert routing.select_model(vendor, task, "Auto").model != model
    assert routing.apply_profile(cfg, "Delete it", "Auto").profile == "Precision"


@pytest.mark.parametrize("vendor", ("anthropic", "gemini", "ollama", "codex", "openai-compatible"))
def test_astra_is_never_mapped_to_another_provider(vendor):
    assert "Astra" not in routing.profiles_for(vendor)
    with pytest.raises(ValueError, match="OpenAI or OpenRouter"):
        routing.select_model(vendor, "Show the menu", "Astra")


@pytest.mark.parametrize("vendor", ("openai", "openrouter"))
def test_astra_screen_request_uses_original_coordinates_and_low_reasoning(monkeypatch, vendor):
    from freefall.providers import openai_responses
    from freefall.types import Frame, Message

    cfg = DesktopConfig(f"{vendor}:previous", "test-key", 0)
    routing.apply_profile(cfg, "Describe the icons", "Astra")
    frame = Frame(b"synthetic", 640, 480, 0)
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if vendor == "openai":
            data = 'data: {"type":"response.output_text.delta","delta":"done"}\n\ndata: [DONE]\n\n'
            return httpx.Response(200, text=data)
        return httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(openai_responses, "client", lambda _: client)
            monkeypatch.setattr(_http, "client", lambda _: client)
            provider = get_provider(cfg.provider, cfg)
            return [piece async for piece in provider.stream(
                [Message("user", "Describe")], images=[frame, frame], max_tokens=cfg.max_tokens,
            )]

    assert asyncio.run(run()) == ["done"]
    request, = calls
    assert request["reasoning"] == {"effort": "low"} and "temperature" not in request
    if vendor == "openai":
        assert request["store"] is False and request["max_output_tokens"] == 2048
        assert request["text"]["verbosity"] == "low"
        parts = request["input"][-1]["content"]
        assert [p["detail"] for p in parts if p["type"] == "input_image"] == ["original"] * 2
    else:
        assert request["max_tokens"] == 2048 and request["verbosity"] == "low"
        parts = request["messages"][-1]["content"]
        assert [p["image_url"]["detail"] for p in parts if p["type"] == "image_url"] == ["original"] * 2


@pytest.mark.parametrize("task, score, expected", [
    ("Could you bring up Notepad?", 0.98, "Fast"),
    ("Czy możesz otworzyć Notatnik?", 0.95, "Fast"),
    ("Could you find this icon?", 0.80, "Balanced"),
    ("Could you show me my work?", 0, "Balanced"),
    ("Could you show me my work?", 1.2, "Balanced"),
    ("Could you show me my work?", True, "Balanced"),
])
def test_optional_jev_refinement_is_text_only_and_may_only_downshift(monkeypatch, task, score, expected):
    calls = []
    cfg = DesktopConfig("openrouter:previous", "test-router", 0, decider="jf", jf_key="test-jev")
    cfg.router_budget_usd = 0.02
    assert routing.apply_profile(cfg, task, "Auto").profile == "Balanced"

    def respond(request):
        calls.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-jev"
        return httpx.Response(200, json={"answers": {"simple_navigation": {"type": "noul", "noul": score}}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr("freefall.decide.jev.client", lambda _: client)
            return await routing.refine_with_jev(cfg, task)

    result = asyncio.run(run())
    body, = calls
    assert body["state"] == {"text": task, "context": {}} and "assets" not in body
    assert result.profile == expected
    assert cfg.provider == "openrouter:" + routing.PRESETS["openrouter"][0 if expected == "Fast" else 1]
    assert cfg.max_edge == (1024 if expected == "Fast" else 1280)
    assert cfg.decider == "jf" and cfg.router_budget_usd == 0.02
    assert "_selected_route" not in cfg.public_dict() and "test-jev" not in result.reason


def test_jev_stays_off_for_fixed_sensitive_ineligible_and_missing_catalog_routes(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(routing, "get_decider", lambda *_: pytest.fail("Unexpected external decision"))
    task = "Could you bring up Notepad?"
    for vendor, request, profile, decision, key, catalog in (
        ("openai", task, "Auto", "local", "test", None),
        ("openai", task, "Auto", "jf", "", None),
        ("openai", task, "Balanced", "jf", "test", None),
        ("openai", task, "Astra", "jf", "test", None),
        ("openrouter", task, "Auto", "jf", "test", [routing.PRESETS["openrouter"][1]]),
        ("openrouter", task, "Custom", "jf", "test", None),
        ("codex", task, "Auto", "jf", "test", None),
        ("openai", "Open Notepad", "Auto", "jf", "test", None),
        ("openai", "Find the invoice then pay", "Auto", "jf", "test", None),
        ("openai", "Can you show my password?", "Auto", "jf", "test", None),
        ("openai", "Czy możesz otworzyć moje konto?", "Auto", "jf", "test", None),
        ("openai", "Can you show sk-123456?", "Auto", "jf", "test", None),
    ):
        cfg = DesktopConfig(f"{vendor}:previous", "test", 0, decider=decision, jf_key=key)
        initial = routing.apply_profile(cfg, request, profile)
        before = cfg.public_dict()
        assert asyncio.run(routing.refine_with_jev(cfg, request, catalog)) == initial
        assert cfg.public_dict() == before


def test_jev_route_timeout_is_bounded_and_cancellation_propagates(monkeypatch):
    task = "Could you bring up Notepad?"
    cfg = DesktopConfig("openai:previous", "test", 0, decider="jf", jf_key="test-jev")
    initial = routing.apply_profile(cfg, task, "Auto")
    cfg.risk_timeout_s = 0.02

    class Slow:
        async def decide(self, questions, *, text):
            await asyncio.sleep(60)

    monkeypatch.setattr(routing, "get_decider", lambda *_: Slow())

    async def run():
        result = await asyncio.wait_for(routing.refine_with_jev(cfg, task), timeout=1)
        assert result.model == initial.model and result.profile == "Balanced"
        assert "unavailable" in result.reason
        work = asyncio.create_task(routing.refine_with_jev(cfg, task))
        await asyncio.sleep(0)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    asyncio.run(run())


def test_reject_missing_preset_without_using_another_model_or_changing_state():
    cfg = Config(provider="openrouter:original", decider="structured:openrouter:original")
    before = cfg.public_dict()
    with pytest.raises(ValueError, match="catalog"):
        routing.apply_profile(cfg, "Open Settings", "Auto", available=[routing.PRESETS["openrouter"][2]])
    assert cfg.public_dict() == before
    with pytest.raises(ValueError):
        routing.select_model("openai", "", "Unknown")


@pytest.mark.parametrize("spec", ["codex:default", "ollama:gemma3:4b", "lmstudio:custom", "openai-compatible:id"])
def test_custom_and_subscription_models_stay_on_their_provider(spec):
    cfg = Config(provider=spec)
    assert routing.apply_profile(cfg, "Compare invoices", "Auto").profile == "Custom"
    assert cfg.provider == spec


def test_explicit_model_keeps_openrouter_suffix():
    explicit = routing.select_model("openrouter", "Open Settings", "Custom", " openrouter:vendor/model:free ")
    assert explicit.model == "vendor/model:free"


def test_agent_decisions_follow_selected_model_and_preserve_tighter_resolution():
    cfg = DesktopConfig("openrouter:initial", "test-router", 0, decider="structured")
    cfg.max_edge = 800
    routing.apply_profile(cfg, "Show Settings", "Auto")
    assert cfg.provider == "openrouter:" + routing.PRESETS["openrouter"][0]
    assert cfg.decider == "structured:" + cfg.provider and cfg.max_edge == 800
    cfg = Config(provider="openai:initial", max_tokens=3200)
    routing.apply_profile(cfg, "Reconcile files", "Auto")
    assert cfg.max_tokens == 3200


def test_cli_profile_and_approval_flags_apply_before_runtime(monkeypatch):
    configs = []

    async def inspect(args, cfg):
        configs.append(cfg)
        return 0

    monkeypatch.setattr(cli, "_run_async", inspect)
    monkeypatch.delenv("FREEFALL_MAX_EDGE", raising=False)
    monkeypatch.delenv("FREEFALL_MAX_TOKENS", raising=False)
    run = ["run", "--provider", "openrouter:custom/model:free", "--text", "Open Notepad", "--decider", "jf"]
    assert cli.main(run + ["--profile", "aUtO", "--windows-hints", "--confirm-every"]) == 0
    cfg = configs.pop()
    assert cfg.provider == "openrouter:" + routing.PRESETS["openrouter"][0] and cfg.max_edge <= 1024
    assert cfg.windows_hints and cfg.confirm_every and cfg.decider == "jf"
    assert cli.main(run + ["--profile", "precision"]) == 0
    cfg = configs.pop()
    assert cfg.provider == "openrouter:" + routing.PRESETS["openrouter"][2] and cfg.max_tokens >= 1600
    assert cli.main(run) == 0
    assert configs.pop().provider == "openrouter:custom/model:free"
    assert cli.main(run + ["--profile", "fast", "--decider", "structured:ollama:local-check"]) == 0
    cfg = configs.pop()
    assert cfg.provider == "openrouter:" + routing.PRESETS["openrouter"][0]
    assert cfg.decider == "structured:ollama:local-check"
    with pytest.raises(SystemExit):
        cli.main(run + ["--profile", "typo"])
    assert not configs


def test_confirm_every_gates_input_and_preserves_hard_denials():
    seen = []

    async def consent(cmd, verdict):
        seen.append(cmd.raw)
        return cmd.verb != "type"

    class UnexpectedRemote:
        async def decide(self, *args, **kwargs):
            pytest.fail("Manual approval should not send a screen to a decider")

    async def check():
        gate = SafetyGate(UnexpectedRemote(), windows=True, live=True, confirm_every=True, confirm=consent)
        actions = ["move 1 2", "click 1 2", "double 1 2", "drag 1 2 3 4", "scroll 1 2 0 5",
                   "press tab", "press ctrl+v", 'type "Hello"']
        for line in actions:
            result = await gate.check(parse_line(line))
            assert result.action == ("deny" if line.startswith("type") else "allow")
        for line in ('type "Remove-Item"', 'type "sudo"', "hold mouse", "hold shift"):
            assert (await gate.check(parse_line(line))).action == "deny"
        for line in ('say "Ready"', "wait 100", 'done "Finished"'):
            assert (await gate.check(parse_line(line))).action == "allow"
        assert seen == actions

    asyncio.run(check())


def test_confirm_every_preview_and_no_callback_are_safe_with_risk_mode_off():
    cmd = parse_line("move 1 2")
    preview = SafetyGate(windows=True, confirm_every=True, mode="off")
    live = SafetyGate(windows=True, confirm_every=True, mode="off", live=True)
    assert asyncio.run(preview.check(cmd)).action == "confirm"
    assert asyncio.run(live.check(cmd)).action == "deny"


def test_voice_key_scope_and_custom_agent_isolation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-env")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "test-other")
    cfg = DesktopConfig("openrouter:example/model", "test-router", 0, voice_key="test-voice", jf_key="test-jev")
    assert cfg.api_key("openai") == "test-voice"
    assert cfg.api_key("typesafe") == "test-jev"
    assert get_provider(cfg.provider, cfg).headers()["authorization"] == "Bearer test-router"
    for key in ("test-env", "test-voice", "test-router", "test-jev"):
        assert key not in repr(cfg.public_dict())
    custom = DesktopConfig("openai-compatible:local", "", 0, voice_key="test-voice",
                           endpoint="http://localhost:8000/v1")
    assert "authorization" not in get_provider(custom.provider, custom).headers()
    assert DesktopConfig("codex:default", "", 0).api_key("openai") == "test-env"


def test_openai_planner_does_not_inherit_voice_only_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = DesktopConfig("openai:planner", "", 0, voice_key="test-voice")
    assert cfg.api_key("openai") is None
    monkeypatch.setenv("OPENAI_API_KEY", "test-env")
    assert cfg.api_key("openai") == "test-env"
    cfg = DesktopConfig("openai:planner", "test-model", 0, voice_key="test-voice")
    assert cfg.api_key("openai") == "test-model"


@pytest.mark.parametrize("answer", ["**blue**.", "RED"])
def test_vision_probe_sends_one_synthetic_jpeg_and_checks_result(monkeypatch, answer):
    calls = []
    closed = []
    monkeypatch.setattr(routing.secrets, "choice", lambda colors: "BLUE")
    monkeypatch.setenv("FREEFALL_OPENROUTER_BASE_URL", "https://router.invalid/v1")
    cfg = DesktopConfig("openrouter:test/vision", "test-token", 0, voice_key="other-token")

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    async def close():
        closed.append(True)

    async def probe():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            monkeypatch.setattr(routing, "aclose_all", close)
            return await routing.vision_probe(cfg)

    if answer == "RED":
        with pytest.raises(ProviderError, match="color"):
            asyncio.run(probe())
    else:
        status = asyncio.run(probe())
        assert "passed" in status and "test/vision" in status and "test-token" not in status
    assert len(calls) == 1 and closed == [True]
    request = calls[0]
    assert str(request.url) == "https://router.invalid/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-token"
    payload = json.loads(request.content)
    assert payload["model"] == "test/vision" and "tools" not in payload
    message, = payload["messages"]
    image, text = message["content"]
    assert message["role"] == "user" and "rectangle" in text["text"]
    assert all(text["text"].count(color) == 1 for color in ("RED", "GREEN", "BLUE", "YELLOW"))
    prefix, encoded = image["image_url"]["url"].split(",", 1)
    assert prefix == "data:image/jpeg;base64"
    with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as frame:
        assert frame.size == (420, 240) and frame.format == "JPEG"
        red, green, blue = frame.getpixel((210, 120))
        assert red < 10 and green < 10 and blue > 245
        assert min(frame.getpixel((0, 0))) > 245


def test_cli_does_not_enable_an_extra_account_for_checks(monkeypatch, tmp_path):
    from freefall.cli import _config_from_args, build_parser
    monkeypatch.delenv("FREEFALL_DECIDER", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "voice-only-key")
    args = build_parser().parse_args(["run", "--provider", "codex:default", "--config", str(tmp_path / "none")])
    assert _config_from_args(args).decider == "local"
    monkeypatch.setenv("FREEFALL_DECIDER", "jf")
    assert _config_from_args(args).decider == "jf"
