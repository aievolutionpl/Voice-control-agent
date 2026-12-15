"""One standalone MCP agent, a synthetic Windows screen and mocked OpenRouter."""
import asyncio
import json
from types import SimpleNamespace

import httpx
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.config import Config
from freefall.mcp import Bridge, build
from freefall.providers import _http
from freefall.types import DisplayGeometry


def test_openrouter_agent_simulates_and_keeps_mcp_tool_names(monkeypatch):
    cfg = Config(provider="openrouter:test/vision:free")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("freefall.mcp.load_config", lambda: cfg)
    monkeypatch.setattr("freefall.mcp.socket_path", lambda _: None)
    monkeypatch.setattr("freefall.server.session.sys", SimpleNamespace(platform="win32"))
    display = DisplayGeometry(1, 0, 0, 128, 96, 1)
    fake = SimpleNamespace(name="synthetic", grab=lambda *_: Image.new("RGB", (128, 96), "orange"))
    monkeypatch.setattr("freefall.capture.displays.pick_display", lambda _: display)
    monkeypatch.setattr("freefall.capture.backends.make_backend", lambda *_: fake)
    requests = []

    def router(request):
        requests.append(request)
        chunks = [
            {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
            {"choices": [{"index": 0, "delta": {"content": "click 2 "}}]},
            {"choices": [{"index": 0, "delta": {"content": '3\ndone "Plan gotowy"\n'}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 8}},
        ]
        lines = [": OPENROUTER PROCESSING", *("data: " + json.dumps(c) for c in chunks), "data: [DONE]"]
        return httpx.Response(200, text="\r\n\r\n".join(lines), headers={"content-type": "text/event-stream"})

    async def run():
        bridge = Bridge()
        app = build(bridge)
        assert app.name == "voice-control-agent"
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(router)) as http,
            create_connected_server_and_client_session(app) as agent,
        ):
            monkeypatch.setattr(_http, "client", lambda _: http)
            tools = {t.name for t in (await agent.list_tools()).tools}
            assert {"freefall_observe", "freefall_run_task", "freefall_act", "freefall_stop"} <= tools
            task = {"text": "Kliknij w okno"}
            missing = await agent.call_tool("freefall_run_task", task)
            assert missing.isError and "OPENROUTER_API_KEY" in missing.content[0].text
            assert bridge.local.capture is None and not requests
            monkeypatch.setenv("OPENROUTER_API_KEY", "test-token")
            assert (await agent.call_tool("freefall_set_mode", {"mode": "drive"})).isError
            observed = await agent.call_tool("freefall_observe", {})
            assert observed.content[1].mimeType == "image/jpeg"
            assert bridge.local.cfg.decider == "local"
            started = await agent.call_tool("freefall_run_task", task)
            task_id = json.loads(started.content[0].text)["task_id"]
            async with asyncio.timeout(5):
                while True:
                    status = await agent.call_tool("freefall_task_status", {"id": task_id})
                    data = json.loads(status.content[0].text)
                    if data["state"] != "active":
                        break
                    await asyncio.sleep(0.01)
            assert data["state"] == "done" and "Plan gotowy" in data["notes"]
            assert len(requests) == 1
            request = requests[0]
            assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
            assert request.headers["authorization"] == "Bearer test-token"
            payload = json.loads(request.content)
            assert payload["model"] == "test/vision:free" and payload["stream"]
            system, user = payload["messages"]
            assert "Windows" in system["content"]
            image, text = user["content"]
            assert image["image_url"]["url"] == "data:image/jpeg;base64," + observed.content[1].data
            assert task["text"] in text["text"] and "dry-run" in text["text"]
        assert bridge.local is None

    asyncio.run(run())
