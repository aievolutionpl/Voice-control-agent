"""Small shared HTTP helpers for adapters (httpx only, no vendor SDKs)."""
from __future__ import annotations

import asyncio
import ipaddress
import json
from typing import Any, AsyncIterator
from weakref import WeakKeyDictionary

import httpx

from ..redact import redact
from .base import ProviderError, StreamTiming, parse_retry_after

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
LOCAL_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
USER_AGENT = "Voice-control-agent/0.5"

_clients: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, httpx.AsyncClient]] = WeakKeyDictionary()


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    h = host.strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def timeout_for(url: str) -> httpx.Timeout:
    try:
        host = httpx.URL(url).host if url else None
    except Exception:
        return DEFAULT_TIMEOUT
    return LOCAL_TIMEOUT if _is_loopback_host(host) else DEFAULT_TIMEOUT


def client(base_url: str = "") -> httpx.AsyncClient:
    """Reuse TLS sessions across turns, bypassing env proxies for loopback hosts."""
    pool = _clients.setdefault(asyncio.get_running_loop(), {})
    c = pool.get(base_url)
    if c is None or c.is_closed:
        try:
            host = httpx.URL(base_url).host if base_url else None
        except Exception:
            host = None
        c = httpx.AsyncClient(
            timeout=timeout_for(base_url),
            headers={"user-agent": USER_AGENT},
            trust_env=not _is_loopback_host(host),
        )
        pool[base_url] = c
    return c


async def aclose_all() -> None:
    for c in _clients.pop(asyncio.get_running_loop(), {}).values():
        await c.aclose()


def redact_error(text: str, api_key: str | None, limit: int = 400) -> str:
    """Redact configured secrets before truncating."""
    extra = (api_key.strip(),) if api_key and api_key.strip() else ()
    return redact(text, extra=extra)[:limit]


def _safe_error_text(body: bytes, limit: int = 400, *, api_key: str | None = None) -> str:
    """Error message only. Drops account ids and other echoed fields."""
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or "request failed")
        elif isinstance(err, list) and err and isinstance(err[0], dict):
            text = str(err[0].get("error", {}).get("message", err[0]))
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    return redact_error(text, api_key, limit)


async def sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
    require_done: bool = False,
    chat_completions: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives."""
    c = client(base_url)
    async with c.stream("POST", url, headers=headers, json=payload) as resp:
        if timing:
            timing.mark_headers()
        if resp.status_code >= 400:
            body = await resp.aread()
            key = resp.request.headers.get("authorization", "").removeprefix("Bearer ")
            detail = _safe_error_text(body, api_key=key)
            raise ProviderError(
                f"HTTP {resp.status_code} from {httpx.URL(url).host}: {detail}",
                status=resp.status_code,
                retry_after=parse_retry_after(resp.headers.get("retry-after")),
            )
        if chat_completions and resp.headers.get("content-type", "").lower().startswith("application/json"):
            # Some compatible gateways ignore stream=true. Accept a complete
            # JSON object, including an API error sent with HTTP status 200.
            await resp.aread()
            try:
                event = resp.json()
            except ValueError:
                raise ProviderError("Malformed JSON model response.") from None
            if not isinstance(event, dict):
                raise ProviderError("Invalid JSON model response.")
            yield event
            return
        async for line in resp.aiter_lines():
            if not line or line.startswith(":"):
                continue
            if chat_completions and not line.startswith(("data:", "event:", "retry:", "id:")):
                raise ProviderError("Malformed event in model stream.")
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    if chat_completions:
                        # Dropping part of a command could change the action.
                        raise ProviderError("Malformed event in model stream.") from None
                    continue
                if chat_completions and not isinstance(event, dict):
                    raise ProviderError("Invalid event in model stream.")
                yield event
        if require_done:
            raise ProviderError("Incomplete model response. Stream ended before [DONE].")


async def post_json(
    url: str, *, headers: dict[str, str], payload: dict[str, Any], base_url: str = "", timeout: float | None = None
) -> dict[str, Any]:
    c = client(base_url)
    resp = await c.post(url, headers=headers, json=payload, timeout=timeout or DEFAULT_TIMEOUT)
    if resp.status_code >= 400:
        raise ProviderError(f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(resp.content)}")
    return resp.json()
