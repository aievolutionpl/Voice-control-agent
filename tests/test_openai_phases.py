"""Only final OpenAI Responses text may reach the desktop command parser."""
import asyncio
import json

import httpx
import pytest

from freefall.providers import ProviderError, openai_responses


def added(index, phase):
    return {"type": "response.output_item.added", "output_index": index,
            "item": {"type": "message", "id": f"msg_{index}", "phase": phase}}


def delta(text, **fields):
    return {"type": "response.output_text.delta", "delta": text, **fields}


def collect(monkeypatch, *events):
    lines = [event if isinstance(event, str) else json.dumps(event) for event in events]
    data = "".join(f"data: {line}\n\n" for line in lines)
    provider = openai_responses.OpenAIResponses(api_key="test")

    async def run():
        mock = httpx.MockTransport(lambda _: httpx.Response(200, text=data))
        async with httpx.AsyncClient(transport=mock) as http:
            monkeypatch.setattr(openai_responses, "client", lambda _: http)
            return [part async for part in provider.stream([])]

    return asyncio.run(run()), provider.timing


def test_interleaved_progress_never_reaches_command_parser(monkeypatch):
    parts, timing = collect(
        monkeypatch,
        added(0, "commentary"),
        delta("click 1 2\n", item_id="msg_0"),
        added(1, "final_answer"),
        delta("wait ", item_id="msg_1"),
        delta("press return\n", output_index=0),
        delta("click 3 4\n", output_index=1, item_id="msg_0"),  # conflicting identity
        delta("click 2 2\n"),  # cannot identify which message owns this delta
        delta("100\n", output_index=1),
        {"type": "response.completed", "response": {"usage": {"input_tokens": 10, "output_tokens": 20}}},
    )
    assert parts == ["wait ", "100\n"]
    assert (timing.input_tokens, timing.output_tokens) == (10, 20)
    assert timing.first_token_at is not None and timing.done_at >= timing.first_token_at


@pytest.mark.parametrize("end", ["[DONE]", {"type": "response.completed", "response": {}}])
@pytest.mark.parametrize("phase", ["commentary", "unknown"])
def test_only_provisional_text_is_a_failure(monkeypatch, end, phase):
    with pytest.raises(ProviderError, match="no final answer"):
        collect(monkeypatch, added(0, phase), delta("click 1 2\n", output_index=0), end)


def test_older_streams_and_explicit_delta_phases(monkeypatch):
    assert collect(monkeypatch, delta("legacy"), "[DONE]")[0] == ["legacy"]
    assert collect(monkeypatch, added(0, None), delta("legacy", item_id="msg_0"), "[DONE]")[0] == ["legacy"]
    assert collect(monkeypatch, delta("skip", phase="commentary"), delta("ok", phase="final_answer"),
                   "[DONE]")[0] == ["ok"]
