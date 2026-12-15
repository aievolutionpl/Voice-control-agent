"""Integration boundaries with a synthetic display, provider and input sink."""
import asyncio
import io
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from freefall import cli, providers, windows_session
from freefall.act import interrupt, windows
from freefall.brain.prompt import system_prompt
from freefall.capture import backends, displays
from freefall.commands import parse_line
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.providers.gemini_computer_use import action_to_lines
from freefall.safety import KillSwitch, SafetyGate
from freefall.safety.gate import Verdict
from freefall.types import DisplayGeometry
from freefall.windows_session import WindowsSession


def test_platform_prompt_and_gemini_clear():
    prompt = system_prompt("norm1000", windows=True, pointer=True)
    assert "0-1000" in prompt and "point " in prompt
    assert "Windows" in prompt and "ctrl+l" in prompt and "cmd+" not in prompt
    assert "Spotlight" in system_prompt()
    lines = action_to_lines("type_text_at", {"clear_before_typing": True, "text": "test"},
                            width=800, height=600, windows=True)
    assert lines == ["press ctrl+a", "press delete", 'type "test"']


def test_key_in_memory_only(monkeypatch):
    pytest.importorskip("tkinter")
    from freefall.desktop import DesktopConfig

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = DesktopConfig("openrouter:test", "sample-secret", 1)
    assert cfg.api_key("openrouter") == "sample-secret"
    assert cfg.api_key("openai") is None
    assert "sample-secret" not in repr(cfg.public_dict())
    assert cfg.decider == "local"


@pytest.mark.parametrize("line", ["press win+r", "press alt+f4", "press shift+del", "press ctrl+w", "press ctrl+v"])
def test_windows_shortcuts_require_consent_even_without_risk_checker(line):
    gate = SafetyGate(mode="off", windows=True)
    assert asyncio.run(gate.check(parse_line(line))).action == "confirm"


def test_windows_text_rules_and_polish_risk():
    gate = SafetyGate(windows=True)
    assert asyncio.run(gate.check(parse_line('type "Remove-Item data"'))).action == "deny"
    verdict = asyncio.run(gate.check(parse_line("click 1 1"), context="Wyślij wiadomość"))
    assert verdict.action == "confirm"


def test_consent_does_not_override_an_emergency_stop(monkeypatch):
    session = WindowsSession(KillSwitch())

    def ask(action, reason):
        session.user_input("mouse_down")
        assert not session.stop.stopped
        session.stop.on_escape(0)
        session.stop.on_escape(0.3)
        return True

    monkeypatch.setattr(windows_session, "_ask", ask)
    assert not asyncio.run(session.confirm(parse_line("press ctrl+v"), Verdict("confirm")))
    assert session.stop.stopped and not session.confirming


def test_user_input_stops_windows_session():
    stop = KillSwitch()
    WindowsSession(stop).user_input("mouse_move")
    assert stop.stopped


def test_capture_failure_cancels_pending_task():
    async def run():
        session = WindowsSession(KillSwitch())
        task = asyncio.create_task(asyncio.sleep(100))
        await session.watch(task, SimpleNamespace(last_error="lost screen"), True)
        with pytest.raises(asyncio.CancelledError):
            await task
        assert session.stop.stopped
    asyncio.run(run())


@pytest.fixture
def simulated(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(displays, "pick_display", lambda index: DisplayGeometry(1, 0, 0, 1280, 800, 1))
    monkeypatch.setattr(displays, "cursor_position", lambda: (1, 2))
    capture = SimpleNamespace(name="synthetic", grab=lambda *_: Image.new("RGB", (1280, 800)))
    monkeypatch.setattr(backends, "make_backend", lambda *_: capture)
    monitor = Mock()
    monitor.start.return_value = monitor
    monitor.error = None
    monkeypatch.setattr(interrupt, "UserInputMonitor", lambda *a, **k: monitor)
    sink = Mock()
    monkeypatch.setattr(windows, "WindowsBackend", sink)
    cfg = Config(provider="fake:demo", decider="openai:unused", data_dir=str(tmp_path), runs_dir=str(tmp_path))
    return cfg, monitor, sink


def test_offline_demo_never_contacts_a_remote_decider_or_creates_live_sink(simulated, monkeypatch):
    cfg, monitor, sink = simulated
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    args = cli.build_parser().parse_args(["run", "--text", "demo"])
    out = io.StringIO()
    assert asyncio.run(cli._run_async(args, cfg, output=out)) == 0
    assert "decider=local" in out.getvalue() and "would post:" in out.getvalue()
    sink.assert_not_called()
    monitor.stop.assert_called_once()


def test_windows_live_rejects_missing_monitor(simulated):
    cfg, monitor, sink = simulated
    cfg.provider = "ollama:test"
    args = cli.build_parser().parse_args(["run", "--live", "--text", "hello"])
    monitor.error = "unavailable"
    assert asyncio.run(cli._run_async(args, cfg)) == 2
    monitor.stop.assert_called_once()
    sink.return_value.post.assert_not_called()
    args.no_tap = True
    assert asyncio.run(cli._run_async(args, cfg)) == 2
    monitor.start.assert_called_once()


def test_approved_plan_uses_windows_prompt_and_backend(simulated, monkeypatch):
    cfg, monitor, sink = simulated
    cfg.provider, cfg.decider = "ollama:test", "local"
    provider = FakeProvider(script='press ctrl+l\ndone "ok"\n')
    monkeypatch.setattr(providers, "get_provider", lambda *_: provider)
    args = cli.build_parser().parse_args(["run", "--live", "--text", "Pokaż adres"])
    assert asyncio.run(cli._run_async(args, cfg)) == 0
    assert "Windows" in provider.calls[0]["messages"][0].content
    assert [call.args[0].key for call in sink.return_value.post.call_args_list] == ["control", "l", "l", "control"]
    monitor.stop.assert_called_once()
