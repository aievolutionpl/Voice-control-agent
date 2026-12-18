import asyncio

from freefall import commands, i18n, os_tools, preferences, routing, usage
from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.config import DEFAULT_BASE_URLS
from freefall.decide.fake import FakeDecider
from freefall.overlay import OverlayState
from freefall.providers.base import Message
from freefall.providers.fake import FakeProvider
from freefall.providers.openrouter import OpenRouterProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame


def test_openrouter_computer_use_catalog_and_priority():
    assert "anthropic/claude-sonnet-5" in routing.OPENROUTER_COMPUTER_USE_MODELS
    assert "bytedance/ui-tars-1.5-7b" in routing.OPENROUTER_COMPUTER_USE_MODELS
    assert "qwen/qwen2.5-vl-7b-instruct:free" in routing.OPENROUTER_COMPUTER_USE_MODELS
    assert len(routing.PRESETS["openrouter"]) == 4

    default_list = routing.prioritize_openrouter_models(None)
    assert default_list[:4] == list(routing.PRESETS["openrouter"])
    assert "bytedance/ui-tars-1.5-7b" in default_list

    # Live catalog membership stays exact so smoke tests & Check API remain strict.
    assert routing.prioritize_openrouter_models(["test/vision"]) == ["test/vision"]
    reordered = routing.prioritize_openrouter_models([
        "z/other-vision",
        "bytedance/ui-tars-1.5-7b",
        "anthropic/claude-sonnet-5",
    ])
    assert reordered == ["anthropic/claude-sonnet-5", "bytedance/ui-tars-1.5-7b", "z/other-vision"]


def test_openrouter_payload_optimizes_gui_computer_use_models():
    frame = Frame(b"\xff\xd8jpeg", 1280, 720, 0.0)
    msgs = [Message("user", "Click Submit")]

    def _image_detail(payload):
        part = next(item for item in payload["messages"][-1]["content"] if item["type"] == "image_url")
        return part["image_url"]["detail"]

    p54 = OpenRouterProvider("openai/gpt-5.4", "sk-or-test", DEFAULT_BASE_URLS["openrouter"]).payload(msgs, [frame], 800)
    assert "temperature" not in p54
    assert p54["reasoning"] == {"effort": "low"}
    assert _image_detail(p54) == "high"

    for slug in ("anthropic/claude-sonnet-5", "bytedance/ui-tars-1.5-7b", "qwen/qwen3-vl-32b-instruct"):
        payload = OpenRouterProvider(slug, "sk-or-test", DEFAULT_BASE_URLS["openrouter"]).payload(msgs, [frame], 800)
        assert payload["reasoning"] == {"enabled": False}
        assert _image_detail(payload) == "high"


def test_usage_estimates_free_and_curated_models():
    assert usage.estimate_cost("qwen/qwen2.5-vl-7b-instruct:free", 100_000, 10_000) == 0.0
    assert usage.estimate_cost("bytedance/ui-tars-1.5-7b", 1_000_000, 1_000_000) > 0.0
    assert usage.estimate_cost("anthropic/claude-sonnet-5", 1_000_000, 0) == 3.0


def test_os_tools_allowlist_and_dry_run():
    assert os_tools.resolve_app("Open Chrome")[0] == "chrome"
    assert os_tools.resolve_app("Otwórz Notatnik")[0] == "notepad"
    assert os_tools.resolve_app("Uruchom kalkulator")[0] == "calculator"
    assert os_tools.resolve_app("rm -rf /") is None
    assert os_tools.resolve_app("cmd.exe /c whoami") is None
    assert "Would launch Notepad" in os_tools.launch_app("notatnik", dry_run=True)


def test_launch_command_parsing_safety_and_brain():
    cmd = commands.parse_line('launch "chrome"')
    assert isinstance(cmd, commands.Command) and cmd.verb == "launch" and cmd.args == {"text": "chrome"}

    alias = commands.parse_line('open_app "notepad"')
    assert isinstance(alias, commands.Command) and alias.verb == "launch" and alias.args == {"text": "notepad"}

    bad = commands.parse_line('launch ""')
    assert isinstance(bad, commands.Rejected)

    async def check_gate():
        gate = SafetyGate()
        v_ok = await gate.check(commands.parse_line('launch "notepad"'))
        v_term = await gate.check(commands.parse_line('launch "terminal"'))
        v_deny = await gate.check(commands.parse_line('launch "powershell -enc abc"'))
        return v_ok, v_term, v_deny

    v_ok, v_term, v_deny = asyncio.run(check_gate())
    assert v_ok.action == "allow"
    assert v_term.action == "confirm"
    assert v_deny.action == "deny"

    # Tutor / guide_only mode must block launch just like click/type.
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1000, 1000, clock.now(), display=DisplayGeometry(1, 0, 0, 1000, 1000, 1.0)))
    ks = KillSwitch()
    brain = Brain(
        provider=FakeProvider(script='launch "chrome"\ndone "guided"\n', chunk=64, delay_s=0.0),
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(FakeDecider({"risk": 0})),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=2, guide_only=True),
        printer=lambda _m: None,
    )
    asyncio.run(brain.run("Open browser"))
    assert any("blocked: guide-only mode" in c for c in brain.confirmed)


def test_pointer_spotlight_overlay_animation():
    st = OverlayState()
    assert not st.has_visuals()

    st.apply({"op": "pointer", "visible": True, "x": 120, "y": 240, "pressed": True, "click": True})
    assert st.has_visuals()
    assert st.spotlight.visible and st.spotlight.pressed and st.spotlight.ripple == 1.0

    st.apply({"op": "pointer", "visible": True, "x": 320, "y": 440, "pressed": False})
    assert st.step(0.02) is True
    assert 120 < st.spotlight.x < 320
    assert st.spotlight.ripple < 1.0

    st.apply({"op": "pointer", "visible": False})
    assert not st.spotlight.visible
    assert not st.has_visuals()


def test_preferences_and_i18n_new_flags():
    prefs = preferences.Preferences()
    assert prefs.cursor_spotlight is True
    assert prefs.voice_auto_run is False
    parsed = preferences._validated({"cursor_spotlight": False, "voice_auto_run": True})
    assert parsed.cursor_spotlight is False
    assert parsed.voice_auto_run is True

    for key in ("chk.spotlight", "chk.voice_auto"):
        assert i18n.tr("en", key) != key
        assert i18n.tr("pl", key) != key


def test_direct_launch_app_scoping():
    from freefall.desktop import Desktop

    # Explicit launch / Polish open commands match cleanly.
    assert Desktop._direct_launch_app("openrouter", 'launch "chrome"')[0] == "chrome"
    assert Desktop._direct_launch_app("openrouter", "Otwórz notatnik")[0] == "notepad"
    assert Desktop._direct_launch_app("openai", "Uruchom kalkulator")[0] == "calculator"

    # Generic English task "Open Notepad" goes to the configured agent (preserving Custom agent HTTPS check).
    assert Desktop._direct_launch_app("openai-compatible", "Open Notepad") is None
    assert Desktop._direct_launch_app("openai-compatible", 'launch "chrome"') is None
    assert Desktop._direct_launch_app("openrouter", "Open Notepad") is None


def test_latest_openrouter_models_and_live_fallback():
    from freefall.providers.openrouter import _vision_model

    for slug in (
        "anthropic/claude-opus-5.5",
        "anthropic/claude-fable-5.2",
        "google/gemini-4-neon",
        "x-ai/grok-4.7",
        "qwen/qwen3-vl-235b-a22b-instruct",
    ):
        assert slug in routing.OPENROUTER_COMPUTER_USE_MODELS
        assert slug in routing.OPENROUTER_MODEL_NOTES

    assert _vision_model({"architecture": {"modality": "text+image->text"}}) is True
    assert _vision_model({"architecture": {"modality": "text->text"}}) is False
    assert _vision_model({"architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}}) is True

    live = ["z/other", "anthropic/claude-haiku-5.5", "anthropic/claude-opus-5.5", "openai/gpt-5.4"]
    assert routing.pick_live_openrouter_model(["test/vision"], "Open settings", "Auto") is None
    assert routing.pick_live_openrouter_model(live, "Open settings", "Fast") == "anthropic/claude-haiku-5.5"
    assert routing.pick_live_openrouter_model(live, "Compare invoices", "Precision") == "anthropic/claude-opus-5.5"
    assert routing.pick_live_openrouter_model(live, "Scroll down", "Auto") == "anthropic/claude-haiku-5.5"


def test_claude_cli_subscription_provider(monkeypatch):
    from freefall.cli import _vendor_has_key
    from freefall.config import Config
    from freefall.providers import claude_cli, get_provider

    assert _vendor_has_key(Config(), "claude-cli:sonnet") is True
    prefs = preferences._validated({"provider": "Claude via Claude Code", "model": "sonnet"})
    assert prefs.provider == "Claude via Claude Code"

    prov = get_provider("claude-cli:sonnet", Config())
    assert prov.name == "claude-cli:sonnet"

    async def fake_status():
        return "claude"

    async def fake_run(args, cwd, prompt=None):
        assert "--tools" in args and "Read" in args
        assert (prompt is not None)
        return 0, b'say "hello"\ndone "ok"\n', b""

    monkeypatch.setattr(claude_cli, "login_status", fake_status)
    monkeypatch.setattr(claude_cli, "_run", fake_run)

    async def run_stream():
        chunks = [c async for c in prov.stream([Message("user", "say hi")], images=[Frame(b"\xff\xd8jpg", 100, 100, 0.0)])]
        return "".join(chunks)

    out = asyncio.run(run_stream())
    assert 'done "ok"' in out
