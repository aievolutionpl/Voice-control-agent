"""Model connection options used by the desktop and CLI diagnostics."""
from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from .config import Config, split_spec
from .providers import ProviderError
from .providers._http import aclose_all
from .providers.openrouter import check_key, list_models

DECIDERS = {"Local rules": "local", "TypeSafe Jev": "jf", "Agent model": "structured"}


def agent_endpoint(raw: str) -> str:
    """Require a trusted HTTPS base URL or a loopback service."""
    value = raw.strip().rstrip("/")
    url = urlsplit(value)
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or "\\" in value or any(c.isspace() for c in value) or url.port == 0
            or not (url.scheme == "https" or (url.scheme == "http" and local))):
        raise ValueError("Use HTTPS or a loopback server such as http://localhost:8000/v1.")
    if url.path.endswith("/chat/completions"):
        raise ValueError("Enter the API base URL without /chat/completions.")
    return value


class DesktopConfig(Config):
    """Keep the supplied keys outside dataclass fields, environment and logs."""

    def __init__(self, spec: str, secret: str, display: int, *, decider="local", jf_key="", endpoint="", voice_key=""):
        if split_spec(spec)[0] == "fake":
            decider = "local"
        if decider == "structured":
            decider = "structured:" + spec
        super().__init__(provider=spec, decider=decider, display=display,
                         runs_dir=str(Path.home() / ".freefall" / "runs"))
        if split_spec(spec)[0] == "openrouter":
            from .audio.stt import DEFAULT_OPENROUTER_STT
            self.stt = DEFAULT_OPENROUTER_STT
        self._secret = secret
        self._voice_key = voice_key
        self._jf_key = jf_key
        self._endpoint = agent_endpoint(endpoint) if endpoint else ""

    def api_key(self, vendor):
        if vendor == "typesafe" and self._jf_key:
            return self._jf_key
        if vendor == split_spec(self.provider)[0]:
            # Never forward an environment credential to a user-entered URL.
            if self._secret or self._endpoint:
                return self._secret or None
            if vendor in ("ollama", "lmstudio"):
                return None
        if vendor == "openai" and self._voice_key and split_spec(self.provider)[0] != vendor:
            return self._voice_key
        return super().api_key(vendor)

    def base_url(self, vendor):
        if vendor == "openai-compatible" and self._endpoint:
            return self._endpoint
        return super().base_url(vendor)


async def openrouter_diagnostics(cfg: Config) -> tuple[bool, list[str]]:
    """Only GET /key (if configured) and /models. Never touches the screen."""
    base_url = cfg.base_url("openrouter")
    key = cfg.api_key("openrouter")
    try:
        # Validate before listing so an invalid key has a clear error.
        async with asyncio.timeout(25):
            if key:
                await check_key(key, base_url)
            models = await list_models(base_url, vision_only=True)
        ids = sorted({m["id"] for m in models if not m["id"].endswith(":batch")})
        if not ids:
            raise ProviderError("OpenRouter returned no compatible vision models.")
        return bool(key), ids
    finally:
        await aclose_all()
