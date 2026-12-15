"""Stream text commands from the OpenAI Responses SSE endpoint."""

import base64
import json
import os
from dataclasses import asdict

from ._http import client
from .base import Frame, Message, ProviderError, StreamTiming


def image_part(frame: Frame, *, original: bool = False):
    data = base64.b64encode(frame.jpeg).decode("ascii")
    part = {"type": "input_image", "image_url": "data:image/jpeg;base64," + data}
    if original:
        part["detail"] = "original"
    return part


def inputs(messages, images, *, original: bool = False):
    items = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not items or items[-1]["role"] != "user":
            items.append({"role": "user", "content": ""})
        text = items[-1]["content"]
        parts = [{"type": "input_text", "text": text}] if text else []
        items[-1]["content"] = parts + [image_part(f, original=original) for f in images]
    return items


class OpenAIResponses:
    supports_images = True
    supports_audio_in = False

    def __init__(
        self, model="gpt-6-luna", *, api_key=None, base_url="https://api.openai.com/v1"
    ):
        self.model = model
        self.name = f"openai:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(
        self, messages: list[Message], *, images=(), tools=(), max_tokens=800
    ):
        self.timing = StreamTiming()
        astra = self.model == "gpt-6.3-astra" or self.model.startswith("gpt-6.3-astra-")
        body = {
            "model": self.model,
            "input": inputs(messages, images, original=astra),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", **asdict(t)} for t in tools]
        key = self.api_key or os.environ["OPENAI_API_KEY"]
        if self.model.startswith("gpt-6"):
            body["reasoning"] = {"effort": "low"}
        if astra and images:
            body["text"] = {"verbosity": "low"}
        # Progress messages may contain provisional command lines. Match deltas
        # to their own item even when multiple output items are interleaved.
        by_id, by_index = {}, {}
        skipped = has_text = False
        async with client(self.base_url).stream(
            "POST",
            f"{self.base_url}/responses",
            headers={"Authorization": f"Bearer {key}"},
            json=body,
        ) as response:
            self.timing.mark_headers()
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = json.loads(data)
                kind = event["type"]
                if kind == "response.output_item.added":
                    item = event["item"]
                    if item.get("type") == "message" or "phase" in item:
                        final = item.get("phase") in (None, "final_answer")
                        if item.get("id") is not None:
                            by_id[item["id"]] = final
                        if event.get("output_index") is not None:
                            by_index[event["output_index"]] = final
                        skipped |= not final
                elif kind == "response.output_text.delta":
                    matches = (by_id.get(event.get("item_id")), by_index.get(event.get("output_index")))
                    # Older Responses streams have no phase metadata. After
                    # commentary, accept only text linked to a final message.
                    phase = event.get("phase")
                    if (phase not in (None, "final_answer") or False in matches
                            or (skipped and True not in matches and phase != "final_answer")):
                        skipped = True
                        continue
                    has_text |= bool(event["delta"].strip())
                    self.timing.mark_token()
                    yield event["delta"]
                elif kind == "response.completed":
                    usage = event["response"].get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                    break
                elif kind in (
                    "error",
                    "response.failed",
                    "response.incomplete",
                    "response.refusal.done",
                ):
                    raise ProviderError(f"OpenAI Responses: {kind}")
            else:
                raise ProviderError("Responses stream ended prematurely")
            if skipped and not has_text:
                raise ProviderError("OpenAI Responses returned no final answer.")
            self.timing.mark_done()


def create(model, config):
    return OpenAIResponses(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
