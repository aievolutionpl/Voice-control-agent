"""OpenRouter chat completions and optional, image-free connection checks."""
from __future__ import annotations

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


class OpenRouterProvider(OpenAICompatibleProvider):
    vendor = "openrouter"

    def headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "authorization": _authorization(self._key),
            "x-title": APP_TITLE,
        }

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # Keep latency low: no reasoning tokens unless the model requires them.
        p["reasoning"] = {"enabled": False}
        return p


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
    return (isinstance(inputs, list) and "image" in inputs and "text" in inputs
            and isinstance(outputs, list) and "text" in outputs)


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
    return OpenRouterProvider(model, config.api_key("openrouter"), config.base_url("openrouter"))
