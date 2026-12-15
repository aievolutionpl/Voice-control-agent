"""No login or model use. Exercise the official CLI boundary with synthetic data."""
import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.providers import Frame, Message, ProviderError, codex, get_provider


def events(*items):
    return b"\n".join(json.dumps(item).encode() for item in items)


FINAL = {"type": "item.completed", "item": {"type": "agent_message", "text": "wait 1\n", "phase": "final_answer"}}
DONE = {"type": "turn.completed", "usage": {"input_tokens": 23, "output_tokens": 4}}


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "existing-user-profile"))
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENROUTER_API_KEY", "CODEX_ACCESS_TOKEN", "NODE_OPTIONS"):
        monkeypatch.setenv(name, "private-value")
    monkeypatch.setattr(codex, "_binary", lambda: "official-test-cli")
    return tmp_path


def test_launch_login_in_own_profile_only_on_explicit_click(isolated, monkeypatch):
    monkeypatch.setattr(codex, "_WINDOWS", True)
    monkeypatch.setattr(codex.subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
    launch = Mock()
    monkeypatch.setattr(codex.subprocess, "Popen", launch)
    get_provider("codex:default")
    launch.assert_not_called()
    codex.launch_login()
    args, kwargs = launch.call_args
    assert args == (["official-test-cli", "login"],)
    assert kwargs["creationflags"] == 16 and not kwargs.get("shell")
    assert kwargs["env"]["CODEX_HOME"] == str(isolated / ".voice-control-agent" / "codex")
    assert "private-value" not in kwargs["env"].values()


def test_windows_resolves_the_native_npm_executable_without_running_the_shim(tmp_path):
    (tmp_path / "codex.cmd").touch()
    assert codex._windows_binary(tmp_path) is None
    exe = (tmp_path / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64"
           / "vendor/x86_64-pc-windows-msvc/bin/codex.exe")
    exe.parent.mkdir(parents=True)
    exe.touch()
    assert codex._windows_binary(tmp_path) == exe


@pytest.mark.parametrize("code,status,expected", [
    (0, b"Logged in using ChatGPT\n", "chatgpt"),
    (1, b"Not logged in", "signed_out"),
    (0, b"Logged in using an API key - private-value", "api_key"),
])
def test_login_status_discloses_only_auth_kind(monkeypatch, code, status, expected):
    run = AsyncMock(return_value=(code, b"", status))
    monkeypatch.setattr(codex, "_run", run)
    assert asyncio.run(codex.login_status()) == expected
    assert run.await_args.args[0] == ["login", "status"]


async def collect(provider, images=()):
    return [s async for s in provider.stream([Message("system", "plan"), Message("user", "Otwórz okno")],
                                            images=images)]


def test_codex_handles_images_and_parallel_text_turns(monkeypatch):
    directories = set()
    monkeypatch.setattr(codex, "login_status", AsyncMock(return_value="chatgpt"))

    async def turn(args, cwd, prompt):
        assert cwd not in directories
        directories.add(cwd)
        assert args[0] == "exec" and args[-2:] == ["--", "-"]
        assert "--ephemeral" in args and "--ignore-user-config" in args and "--strict-config" in args
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert 'approval_policy="never"' in args and 'forced_login_method="chatgpt"' in args
        assert 'web_search="disabled"' in args and 'mcp_servers={}' in args
        for feature in ("shell_tool", "unified_exec", "apps", "hooks", "computer_use", "plugins", "view_image"):
            assert args[args.index(feature) - 1] == "--disable"
        assert "Otwórz okno" in prompt.decode("utf-8") and "Otwórz okno" not in str(args)
        if "--image" in args:
            assert "--model" not in args
            assert (Path(cwd) / args[args.index("--image") + 1]).read_bytes() == b"synthetic"
        else:
            assert args[args.index("--model") + 1] == "my-model"
            assert not list(Path(cwd).iterdir())
        await asyncio.sleep(0)
        return 0, events({"type": "thread.started"}, {"type": "turn.started"},
                         {"type": "item.completed", "item": {"type": "reasoning", "text": "ignore"}},
                         FINAL, DONE), b"private-value"

    monkeypatch.setattr(codex, "_run", turn)
    provider = get_provider("codex:default")

    async def run():
        return await asyncio.gather(collect(provider, [Frame(b"synthetic", 4, 2, 0)]),
                                    collect(get_provider("codex:my-model")))

    assert asyncio.run(run()) == [["wait 1\n"], ["wait 1\n"]]
    assert len(directories) == 2 and not any(Path(d).exists() for d in directories)
    assert provider.timing.input_tokens == 23 and provider.timing.output_tokens == 4


@pytest.mark.parametrize("output", [
    events(FINAL),
    events(FINAL, {"type": "turn.failed", "error": {"message": "private-value"}}),
    events(FINAL, {"type": "item.started", "item": {"type": "command_execution"}}, DONE),
    events({"type": "item.completed", "item": {"type": "mcp_tool_call"}}, FINAL, DONE),
    events({"type": "item.completed", "item": {"type": "agent_message", "phase": "commentary"}}, DONE),
    b"not-json-private-value",
])
def test_never_emit_on_tool_or_failed_turn(monkeypatch, output):
    monkeypatch.setattr(codex, "login_status", AsyncMock(return_value="chatgpt"))
    monkeypatch.setattr(codex, "_run", AsyncMock(return_value=(0, output, b"private-value")))
    with pytest.raises(ProviderError) as err:
        asyncio.run(anext(get_provider("codex:default").stream([])))
    assert "private-value" not in str(err.value)


def test_refuse_api_billing_and_cli_flags(monkeypatch):
    turn = AsyncMock()
    monkeypatch.setattr(codex, "login_status", AsyncMock(return_value="api_key"))
    monkeypatch.setattr(codex, "_run", turn)
    with pytest.raises(ProviderError):
        asyncio.run(collect(get_provider("codex:default")))
    with pytest.raises(ProviderError):
        get_provider("codex:--flag")
    turn.assert_not_awaited()


@pytest.mark.parametrize("error", [asyncio.CancelledError, TimeoutError])
def test_windows_process_tree_closed_on_stop(isolated, monkeypatch, error):
    monkeypatch.setattr(codex, "_WINDOWS", True)
    monkeypatch.setattr(codex.subprocess, "CREATE_NO_WINDOW", 8, raising=False)
    proc = Mock(returncode=None, pid=42, communicate=AsyncMock(side_effect=error), wait=AsyncMock())
    job = Mock()
    monkeypatch.setattr(codex, "_windows_job", lambda pid: job)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    with pytest.raises(ProviderError if error is TimeoutError else error):
        asyncio.run(codex._run(["exec"], str(isolated), b"test"))
    job.Close.assert_called_once()
    proc.kill.assert_called_once()
    proc.wait.assert_awaited_once()


@pytest.mark.skipif(not codex._WINDOWS, reason="Windows Job Objects")
def test_windows_job_can_run_an_isolated_child(isolated, monkeypatch):
    monkeypatch.setattr(codex, "_binary", lambda: sys.executable)
    args = ["-I", "-B", "-c", "import sys\nprint(sys.stdin.read())"]
    code, out, _ = asyncio.run(codex._run(args, str(isolated), b"test"))
    assert code == 0 and out.strip() == b"test"
