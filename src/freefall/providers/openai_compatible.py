"""OpenAI-compatible Chat Completions streaming: Ollama, LM Studio, vLLM, any
server that speaks /v1/chat/completions. OpenRouter subclasses this."""
from __future__ import annotations

from contextlib import aclosing
from typing import AsyncIterator, Sequence

import httpx

from ..commands import model_space
from ._http import redact_error, sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec


def build_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    out: list[dict] = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not out or out[-1]["role"] != "user":
            out.append({"role": "user", "content": ""})
        text = out[-1]["content"]
        parts: list[dict] = [{"type": "image_url", "image_url": {"url": f.data_url()}} for f in images]
        if text:
            parts.append({"type": "text", "text": text})
        out[-1]["content"] = parts
    return {
        "model": model,
        "messages": out,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream_options": {"include_usage": True},
    }


class OpenAICompatibleProvider:
    supports_images = True
    supports_audio_in = False
    vendor = "openai-compatible"

    def __init__(self, model: str, api_key: str | None, base_url: str, vendor: str | None = None):
        if vendor:
            self.vendor = vendor
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._key = api_key.strip() if api_key else None
        self.base_url = (base_url or "").rstrip("/")
        self.timing = StreamTiming()
        # One endpoint, many vendors' models: Gemini models (e.g. OpenRouter's
        # google/gemini-*) point on a 0-1000 grid, the rest in pixels.
        self.coordinate_space = model_space(model)

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self._key:
            if not self._key.isascii() or not self._key.isprintable() or " " in self._key:
                raise ProviderError(f"{self.vendor}: Invalid API key. Enter the key without a Bearer prefix.")
            h["authorization"] = f"Bearer {self._key}"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        return build_payload(self.model, messages, images, max_tokens)

    def _start_request(self) -> None:
        """Optional provider check before starting HTTP."""

    def _finish_request(self, usage: dict) -> None:
        """Receive the last usage report once, including on failure or cancellation."""

    def _error(self, error) -> ProviderError:
        # Some providers include raw upstream responses and account metadata.
        # Only the human-readable message belongs in the local task log.
        message = error.get("message") if isinstance(error, dict) else error
        detail = message if isinstance(message, str) else "Request failed."
        return ProviderError(f"{self.vendor} error: {redact_error(detail, self._key, 200)}")

    def _text(self, event: dict) -> str:
        if event.get("error") is not None:
            raise self._error(event["error"])
        choices = event.get("choices") or []
        if not choices:  # final usage chunk
            return ""
        if not isinstance(choices, list) or not isinstance(choices[0], dict):
            raise ProviderError(f"{self.vendor}: Invalid choices in model response.")
        # We request a single completion. Never splice alternatives into commands.
        choice = choices[0]
        if choice.get("error") is not None:
            raise self._error(choice["error"])
        if choice.get("index", 0) != 0:
            return ""
        reason = choice.get("finish_reason")
        if reason in ("error", "length", "content_filter"):
            raise ProviderError(f"{self.vendor}: Incomplete response ({reason}).")
        delta = choice.get("delta", choice.get("message", {}))
        if delta is None and reason == "stop":
            return ""
        text = delta.get("content") if isinstance(delta, dict) else None
        if not isinstance(delta, dict) or (text is not None and not isinstance(text, str)):
            raise ProviderError(f"{self.vendor}: Invalid content in model response.")
        return text or ""

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError(f"no base URL for {self.vendor}")
        timing = self.timing = StreamTiming()
        has_text = False
        usage = {}
        events = sse_json(
            f"{self.base_url}/chat/completions",
            headers=self.headers(),
            payload=self.payload(messages, images, max_tokens),
            timing=timing,
            base_url=self.base_url,
            require_done=self.vendor == "openrouter",
            chat_completions=True,
        )
        self._start_request()
        try:
            async with aclosing(events):
                async for ev in events:
                    if isinstance(ev.get("usage"), dict):
                        usage = ev["usage"]
                        timing.input_tokens = usage.get("prompt_tokens")
                        timing.output_tokens = usage.get("completion_tokens")
                    text = self._text(ev)
                    if text:
                        has_text = has_text or bool(text.strip())
                        timing.mark_token()
                        yield text
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ProviderError(f"{self.vendor} connection failed ({type(exc).__name__}).") from None
        finally:
            self._finish_request(usage)
        if not has_text:
            hint = " Choose a model that accepts images and returns text." if images else ""
            raise ProviderError(f"{self.vendor}: Model returned no text.{hint}")
        timing.mark_done()


def create(model: str, config, vendor: str = "openai-compatible") -> OpenAICompatibleProvider:
    # A key for a custom agent must never follow a switch to an unrelated
    # Ollama, LM Studio or vLLM server. Each can opt in via --key-env.
    return OpenAICompatibleProvider(model, config.api_key(vendor), config.base_url(vendor), vendor=vendor)
