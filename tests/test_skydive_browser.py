import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall import commands, preferences
from freefall.act.events import HeldState, plan_events
from freefall.act.executor import Executor
from freefall.act.mapping import Mapping
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.browser_cdp import BrowserController, BrowserError
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.overlay import OverlayState
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1000, 1000, 1.0)


def _make_brain(script, *, browser=None, on_overlay=None, decider=None, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1000, 1000, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=64, delay_s=0.0)
    decider = decider or FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(**{"max_turns": 4, "coordinate_space": "norm1000", **cfg}),
        printer=lambda _msg: None,
        on_overlay=on_overlay,
        browser=browser,
    )
    return brain, provider, backend


# ---------------------------------------------------------------- commands ---
def test_overlay_commands_parse_format_and_scale():
    hl = commands.parse_line('highlight 100 200 300 400 "Click button"')
    assert hl is not None and hl.verb == "highlight"
    assert hl.args == {"x": 100, "y": 200, "w": 300, "h": 400, "text": "Click button"}
    scaled_hl = commands.grid_to_frame(hl, 1920, 1080)
    assert scaled_hl.args["x"] == round(100 * 1920 / 1000)
    assert scaled_hl.args["y"] == round(200 * 1080 / 1000)
    assert 'highlight ' in commands.format_command(scaled_hl)

    ar = commands.parse_line('arrow 10 20 500 600 "Look here"')
    assert ar is not None and ar.verb == "arrow"
    scaled_ar = commands.grid_to_frame(ar, 2000, 1000)
    assert (scaled_ar.args["x1"], scaled_ar.args["x2"]) == (20, 1000)
    assert 'arrow 20 ' in commands.format_command(scaled_ar)

    an = commands.parse_line('annotate 250 500 "Step 1"')
    assert an is not None and an.verb == "annotate"
    scaled_an = commands.grid_to_frame(an, 2000, 1000)
    assert (scaled_an.args["x"], scaled_an.args["y"]) == (500, 500)
    assert commands.format_command(scaled_an) == 'annotate 500 500 "Step 1"'

    cm = commands.parse_line("clear_marks")
    assert cm is not None and cm.verb == "clear_marks"


def test_web_commands_parse_and_reject_unsafe_urls():
    c1 = commands.parse_line('web open "https://example.com/docs"')
    assert c1 is not None and c1.verb == "web" and c1.args["op"] == "open"

    c2 = commands.parse_line('web new_tab "example.org"')
    assert c2 is not None and c2.args["url"] == "https://example.org"

    c3 = commands.parse_line('web fill "Email" "user@example.com"')
    assert c3 is not None and c3.args == {"op": "fill", "target": "Email", "text": "user@example.com"}

    for sub in ("tabs", "inspect", "extract", "back", "forward", "reload", "close_tab"):
        parsed = commands.parse_line(f"web {sub}")
        assert parsed is not None and parsed.args["op"] == sub

    assert commands.parse_line("web tab 2").args == {"op": "tab", "text": "2"}
    assert commands.parse_line('web search "openai skydive"').args["op"] == "search"
    assert commands.parse_line('web click "Sign in"').args["text"] == "Sign in"
    assert commands.parse_line('web scroll_to "Pricing"').args["text"] == "Pricing"

    for bad_url in (
        "javascript:alert(1)",
        "JavaScript:alert(1.0)",
        "JavaScript:a@evil.com",
        "DATA:text/html,<h1>x</h1>",
        "https://user:pass@example.com/login",
        "file:///etc/passwd",
        "data:text/html,<h1>x</h1>",
        "http://169.254.169.254/latest/meta-data",
    ):
        assert isinstance(commands.parse_line(f'web open "{bad_url}"'), commands.Rejected)
    local = commands.parse_line('web open "http://localhost:3000/app"')
    assert isinstance(local, commands.Command) and local.args["url"] == "http://localhost:3000/app"
    hostport = commands.parse_line('web open "example.com:8443/app"')
    assert isinstance(hostport, commands.Command) and hostport.args["url"] == "https://example.com:8443/app"


# ------------------------------------------------------------------ safety ---
def test_safety_gate_web_rules_and_confirm_every():
    gate = SafetyGate()
    deny_fill = commands.parse_line('web fill "Terminal" "rm -rf /"')
    assert gate.rule_check(deny_fill).action == "deny"

    close_tab = commands.parse_line("web close_tab")
    assert gate.rule_check(close_tab).action == "confirm"

    web_click = commands.parse_line('web click "Submit"')
    web_inspect = commands.parse_line("web inspect")
    hl = commands.parse_line("highlight 10 10 50 50")
    assert gate.needs_risk_check(web_click) is True
    assert gate.needs_risk_check(web_inspect) is False

    strict = SafetyGate(confirm_every=True)
    assert asyncio.run(strict.assess(web_click, {})).action == "confirm"
    assert asyncio.run(strict.assess(web_inspect, {})).action == "allow"
    assert asyncio.run(strict.assess(hl, {})).action == "allow"


# ------------------------------------------------------------------ speed ----
def test_action_speed_profiles_drag_steps():
    m = Mapping.for_frame(Frame(b"", 1000, 1000, 0.0, display=DISPLAY))
    cmd = commands.parse_line("drag 100 100 300 300")
    fast = [e for e in plan_events(cmd, m, HeldState(), action_speed="fast") if e.kind == "mouse_drag"]
    balanced = [e for e in plan_events(cmd, m, HeldState(), action_speed="balanced") if e.kind == "mouse_drag"]
    deliberate = [e for e in plan_events(cmd, m, HeldState(), action_speed="deliberate") if e.kind == "mouse_drag"]
    assert len(fast) < len(balanced) < len(deliberate)


# --------------------------------------------------------------- browser_cdp -
def test_browser_cdp_refuses_non_loopback_ws():
    ctrl = BrowserController(port=9222)
    with pytest.raises(BrowserError, match="non-loopback"):
        asyncio.run(ctrl._cdp("ws://evil.example.com:9222/devtools/page/1", "Page.reload"))


def test_browser_cdp_operations_and_password_protection():
    ctrl = BrowserController(port=9222)
    tabs = [
        {"id": "T1", "type": "page", "title": "Example", "url": "https://example.com", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/1"},
        {"id": "T2", "type": "page", "title": "Docs", "url": "https://docs.python.org", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/2"},
    ]

    async def fake_http(method, path):
        if path == "/json/list":
            return tabs
        if path.startswith("/json/new?"):
            return {"id": "T3", "title": "New", "url": "https://example.org"}
        return {}

    cdp_calls = []

    async def fake_cdp(ws, method, params=None):
        cdp_calls.append((ws, method, params or {}))
        if method == "Page.getNavigationHistory":
            return {"currentIndex": 1, "entries": [{"id": 10, "url": "https://a.test"}, {"id": 11, "url": "https://b.test"}]}
        return {}

    async def fake_eval(ws, expr):
        if "elements" in expr:
            return {
                "title": "Example",
                "url": "https://example.com",
                "vw": 1280,
                "vh": 720,
                "elements": [{"i": 1, "role": "button", "label": "Continue", "x": 400, "y": 300, "w": 120, "h": 40}],
            }
        if "headings" in expr:
            return {"title": "Example", "url": "https://example.com", "headings": ["Welcome"], "errors": [], "text": "Hello world"}
        if "const forFill" in expr:
            if '"Password"' in expr:
                return {"found": False, "password": True, "label": "Password"}
            if "forFill = true" in expr:
                return {"found": True, "label": "Email", "x": 200, "y": 150}
            return {"found": True, "label": "Continue", "x": 400, "y": 300}
        if "scrollIntoView" in expr:
            return {"scrolled": True, "preview": "Pricing"}
        return {}

    ctrl.is_available = AsyncMock(return_value=True)  # type: ignore[method-assign]
    ctrl._http = fake_http  # type: ignore[method-assign]
    ctrl._cdp = fake_cdp  # type: ignore[method-assign]
    ctrl._eval = fake_eval  # type: ignore[method-assign]

    assert "Open tabs:" in asyncio.run(ctrl.execute("tabs", {}))
    assert "Switched to tab #2: Docs" in asyncio.run(ctrl.execute("tab", {"text": "2"}))
    assert "Navigated active tab" in asyncio.run(ctrl.execute("open", {"url": "https://example.com"}))
    assert "Navigated back" in asyncio.run(ctrl.execute("back", {}))
    assert "[1] button 'Continue'" in asyncio.run(ctrl.execute("inspect", {}))
    assert "Hello world" in asyncio.run(ctrl.execute("extract", {}))
    assert "Clicked web element 'Continue'" in asyncio.run(ctrl.execute("click", {"text": "Continue"}))
    assert "Filled 'Email'" in asyncio.run(ctrl.execute("fill", {"target": "Email", "text": "a@b.test"}))
    assert "Scrolled to 'Pricing'" in asyncio.run(ctrl.execute("scroll_to", {"text": "Pricing"}))
    with pytest.raises(BrowserError, match="password"):
        asyncio.run(ctrl.execute("fill", {"target": "Password", "text": "secret"}))
    assert any(m == "Input.insertText" for _, m, _ in cdp_calls)


# ------------------------------------------------------------------ overlay --
def test_overlay_state_marks_click_preview_and_clear():
    state = OverlayState(max_marks=3)
    state.apply({"op": "highlight", "x": 10, "y": 20, "w": 100, "h": 40, "text": "Click"})
    state.apply({"op": "arrow", "x1": 0, "y1": 0, "x2": 10, "y2": 20, "text": "Here"})
    state.apply({"op": "click_preview", "x": 50, "y": 60, "text": "click 50 60"})
    state.apply({"op": "click_preview", "x": 70, "y": 80, "text": "click 70 80"})
    previews = [m for m in state.marks if m.kind == "click_preview"]
    assert len(previews) == 1 and previews[0].coords == (70, 80)

    state.apply({"op": "annotate", "x": 30, "y": 30, "text": "Note"})
    assert len(state.marks) == 3  # capped at max_marks
    state.apply({"op": "clear"})
    assert state.marks == []


# -------------------------------------------------------------- brain/skydive -
def test_brain_live_steering_and_overlay_events():
    events = []
    scripts = ['highlight 100 200 50 50 "Here"\nclick 100 200\n', 'done "finished"\n']
    brain, provider, backend = _make_brain(scripts, on_overlay=events.append)
    brain.steer("Click Save instead of Cancel")
    result = asyncio.run(brain.run("Initial task"))
    assert result.status == "done"
    ctx1 = provider.calls[0]["messages"][1].content
    assert "Live user steering: Click Save instead of Cancel" in ctx1
    ops = [e["op"] for e in events]
    assert "highlight" in ops and "click_preview" in ops
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]


def test_brain_guide_only_blocks_mutations_and_allows_web_inspect():
    events = []
    browser = AsyncMock()
    browser.is_available = AsyncMock(return_value=True)
    browser.context_summary = AsyncMock(return_value="Browser active tab: [0] Example (https://example.com)")
    browser.execute = AsyncMock(return_value="Page: Example (https://example.com) viewport 1000x1000")

    scripts = [
        'highlight 100 100 200 50 "Target"\nweb inspect\nclick 150 120\nweb click "Submit"\n',
        'done "guided"\n',
    ]
    brain, provider, backend = _make_brain(
        scripts,
        browser=browser,
        on_overlay=events.append,
        guide_only=True,
        browser_cdp=True,
    )
    result = asyncio.run(brain.run("Show user where to click"))
    assert result.status == "done"
    assert backend.posted == []
    assert any(e["op"] == "highlight" for e in events)
    browser.execute.assert_awaited_once_with("inspect", {"op": "inspect"})
    ctx2 = provider.calls[1]["messages"][1].content
    assert "Guide-only mode is active" in ctx2


# --------------------------------------------------------------- preferences -
def test_preferences_round_trip_wave2_fields(tmp_path):
    p = preferences.Preferences(action_speed="Deliberate", guide_only=True, cdp_port=9333)
    preferences.save_preferences(p, path=tmp_path)
    loaded = preferences.load_preferences(path=tmp_path)
    assert loaded.action_speed == "Deliberate"
    assert loaded.guide_only is True
    assert loaded.cdp_port == 9333

    # Out-of-bounds cdp_port and invalid speed fall back cleanly
    (tmp_path / "preferences.json").write_text('{"action_speed": "Warp", "cdp_port": 80}', encoding="utf-8")
    sanitized = preferences.load_preferences(path=tmp_path)
    assert sanitized.action_speed == "Balanced"
    assert sanitized.cdp_port == 9222


def test_overlay_clear_preview_preserves_tutor_marks():
    state = OverlayState()
    state.apply({"op": "highlight", "x": 10, "y": 10, "w": 40, "h": 20, "text": "Keep"})
    state.apply({"op": "click_preview", "x": 20, "y": 20, "text": "click"})
    state.apply({"op": "clear_preview"})
    assert len(state.marks) == 1 and state.marks[0].kind == "highlight"


def test_launch_debug_browser_validates_port_and_url():
    from freefall.browser_cdp import launch_debug_browser

    with pytest.raises(BrowserError, match="1024 and 65535"):
        launch_debug_browser(port=80)
    with pytest.raises(BrowserError, match="unsafe"):
        launch_debug_browser(port=9222, url="javascript:alert(1)")


def test_offline_demo_and_closed_cdp_make_no_http_calls(monkeypatch):
    import socket
    from unittest.mock import patch

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        unused_port = s.getsockname()[1]

    with patch("httpx.AsyncClient.send", side_effect=AssertionError("Unexpected HTTP call")):
        assert asyncio.run(BrowserController(port=unused_port).is_available()) is False
        brain, _provider, _backend = _make_brain(['done "ok"\n'], browser_cdp=True, cdp_port=unused_port)
        assert brain._get_browser() is None
        res = asyncio.run(brain.run("demo"))
        assert res.status == "done"

