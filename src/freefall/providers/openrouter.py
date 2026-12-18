"""OpenRouter chat completions and optional, image-free connection checks."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Sequence

import httpx

from ..config import DEFAULT_BASE_URLS
from . import _http
from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

DEFAULT_URL = DEFAULT_BASE_URLS["openrouter"]
APP_TITLE = "Voice-control-agent"


def _authorization(api_key: str | None) -> str:
    key = (api_key or "").strip()
    if not key:
        raise ProviderError("No OpenRouter API key. Set OPENROUTER_API_KEY.")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ProviderError("Invalid OpenRouter key. Paste the key alone, without spaces or a Bearer prefix.")
    return f"Bearer {key}"


REASONING_HEADROOM = 2048
MANDATORY_REASONING = {"effort": "low", "exclude": True}


def reasoning_mandatory(exc: ProviderError) -> bool:
    """OpenRouter refused `reasoning: {enabled: false}` for this model."""
    text = str(exc)
    return text.startswith("HTTP 400 from ") and "reasoning is mandatory" in text.lower()


class OpenRouterProvider(OpenAICompatibleProvider):
    vendor = "openrouter"
    reasoning_required = False

    def __init__(self, model: str, api_key: str | None, base_url: str, *, budget_usd: float = 0):
        super().__init__(model, api_key, base_url)
        try:
            self._budget = Decimal(str(budget_usd))
        except InvalidOperation:
            raise ProviderError("Invalid OpenRouter planner budget.") from None
        if not self._budget.is_finite() or self._budget < 0:
            raise ProviderError("OpenRouter planner budget must be finite and nonnegative.")
        self._requests = self._priced = 0
        self._input = self._output = 0
        self._cost = Decimal(0)

    def _start_request(self) -> None:
        # A request can itself exceed this threshold. Only *later* requests on
        # this instance can be stopped, based on previously reported charges.
        if self._budget:
            if self._requests > self._priced:
                raise ProviderError("OpenRouter planner stopped because the previous cost is unknown.")
            if self._cost >= self._budget:
                raise ProviderError("OpenRouter planner budget reached. No further request sent.")
        self._requests += 1

    def _finish_request(self, usage: dict) -> None:
        # Usage snapshots can repeat in a stream. Count the last one once.
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if type(prompt) is int and prompt >= 0:
            self._input += prompt
        if type(completion) is int and completion >= 0:
            self._output += completion
        cost = usage.get("cost")
        if type(cost) in (float, int):
            amount = Decimal(str(cost))
            if amount.is_finite() and amount >= 0:
                self._cost += amount
                self._priced += 1

    def usage_summary(self) -> str:
        count = "request" if self._requests == 1 else "requests"
        cost = f"${self._cost:.8f} reported" if self._priced else "cost unavailable"
        if self._priced and self._priced < self._requests:
            cost += " (partial, some costs unavailable)"
        return (
            f"OpenRouter planner only | {self._requests} {count} | "
            f"{self._input} input, {self._output} output tokens reported | {cost}"
        )

    def headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "authorization": _authorization(self._key),
            "x-title": APP_TITLE,
        }

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        effective_tokens = max_tokens + REASONING_HEADROOM if self.reasoning_required else max_tokens
        p = super().payload(messages, images, effective_tokens)
        model = self.model.partition(":")[0].lower()
        gpt6 = model == "openai/gpt-6" or model.startswith(("openai/gpt-6.", "openai/gpt-6-"))
        gpt5 = model.startswith("openai/gpt-5")
        claude55 = model.startswith("anthropic/claude-") and model.endswith("-5.5")
        gui_vision = model.startswith((
            "anthropic/claude-",
            "openai/gpt-4",
            "google/gemini-",
            "x-ai/grok-4",
            "bytedance/ui-tars",
            "qwen/qwen",
            "z-ai/glm-4",
            "meta-llama/llama-4",
            "moonshotai/kimi-",
            "deepseek/deepseek-v4",
        ))
        if self.reasoning_required:
            p.pop("temperature", None)
            p["reasoning"] = dict(MANDATORY_REASONING)
        elif gpt6 or gpt5 or claude55:
            # These families omit temperature. Several variants require thinking.
            p.pop("temperature", None)
            p["reasoning"] = {"effort": "low"}
        else:
            p["reasoning"] = {"enabled": False}
        p["usage"] = {"include": True}
        if images and (model == "openai/gpt-6.3-astra" or model.startswith("openai/gpt-6.3-astra-")):
            p["verbosity"] = "low"
            for part in p["messages"][-1]["content"]:
                if part["type"] == "image_url":
                    part["image_url"]["detail"] = "original"
        elif images and (gpt5 or claude55 or gui_vision):
            for part in p["messages"][-1]["content"]:
                if part["type"] == "image_url":
                    part["image_url"].setdefault("detail", "high")
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools=(),
        max_tokens: int = 800,
    ):
        try:
            async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yield text
            return
        except ProviderError as exc:
            if self.reasoning_required or not reasoning_mandatory(exc):
                raise
        self.reasoning_required = True
        async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield text


async def _metadata(base_url: str, path: str, headers: dict[str, str]):
    """Do not surface account metadata, provider error bodies or request headers."""
    base_url = base_url.rstrip("/")
    try:
        response = await _http.client(base_url).get(f"{base_url}/{path}", headers=headers, timeout=15.0)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ProviderError(f"OpenRouter connection failed ({type(exc).__name__}).") from None
    if not response.is_success:
        hint = " Check OPENROUTER_API_KEY." if response.status_code in (401, 403) else ""
        raise ProviderError(f"OpenRouter /{path} returned HTTP {response.status_code}.{hint}")
    try:
        return response.json()["data"]
    except (ValueError, KeyError, TypeError):
        raise ProviderError(f"Invalid OpenRouter /{path} response.") from None


async def check_key(api_key: str | None, base_url: str = DEFAULT_URL) -> None:
    """Verify the key via GET /key. No model invocation, prompt or screenshot."""
    data = await _metadata(base_url, "key", {"authorization": _authorization(api_key), "x-title": APP_TITLE})
    if not isinstance(data, dict):
        raise ProviderError("Invalid OpenRouter /key response.")


def _vision_model(model: dict) -> bool:
    arch = model.get("architecture")
    if not isinstance(arch, dict):
        return False
    inputs, outputs = arch.get("input_modalities"), arch.get("output_modalities")
    if (isinstance(inputs, list) and "image" in inputs and "text" in inputs
            and isinstance(outputs, list) and "text" in outputs):
        return True
    modality = str(arch.get("modality") or "").lower()
    if "image" in modality and "text" in modality and ("->text" in modality or "->" not in modality):
        return True
    return False


async def list_models(base_url: str = DEFAULT_URL, *, vision_only: bool = False) -> list[dict]:
    """Fetch public model IDs. The planner needs text + screenshot input and text output."""
    data = await _metadata(base_url, "models", {})
    if not isinstance(data, list):
        raise ProviderError("Invalid OpenRouter /models response.")
    return [
        m for m in data
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"].strip()
        and (not vision_only or _vision_model(m))
    ]


def create(model: str, config) -> OpenRouterProvider:
    return OpenRouterProvider(
        model, config.api_key("openrouter"), config.base_url("openrouter"),
        budget_usd=getattr(config, "router_budget_usd", 0),
    )
