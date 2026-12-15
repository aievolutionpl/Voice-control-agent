"""Select a computer-work model before capture. Never move tasks between accounts."""
from __future__ import annotations

import asyncio
import io
import re
import secrets
import time
from dataclasses import dataclass

from .config import split_spec
from .decide.local import risk_level
from .providers import get_provider, ProviderError
from .providers._http import aclose_all
from .types import Frame, Message

PROFILES = ("Auto", "Fast", "Balanced", "Precision", "Custom")
_OPENAI = ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol")
PRESETS = {
    "openai": _OPENAI,
    "openrouter": tuple("openai/" + model for model in _OPENAI),
    "gemini": ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-carbon"),
    "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"),
}
PROVIDERS = {
    "Demo offline": "fake:demo",
    "OpenRouter": "openrouter:" + PRESETS["openrouter"][1],
    "ChatGPT via Codex": "codex:default",
    "OpenAI": "openai:" + PRESETS["openai"][1],
    "Google Gemini": "gemini:" + PRESETS["gemini"][1],
    "Anthropic": "anthropic:" + PRESETS["anthropic"][1],
    "Ollama": "ollama:gemma3",
    "LM Studio": "lmstudio:local-model",
    "Custom agent": "openai-compatible:local-model",
}
_COMPLEX = re.compile(
    r"\b(?:compare|verify|reconcile|spreadsheet|excel|invoice|analyse|analyze|debug|then|"
    r"porównaj|porownaj|zweryfikuj|sprawdź|arkusz|faktur\w*|następnie|potem)\b", re.I)
_SIMPLE = re.compile(
    r"^(?:please |proszę )?(?:open|show|scroll|focus|switch|go to|otwórz|otworz|pokaż|pokaz|"
    r"przewiń|przewin|przełącz)\b", re.I)


@dataclass(frozen=True)
class Route:
    model: str
    profile: str
    reason: str


def select_model(vendor: str, task: str, profile: str, manual: str = "",
                 available: list[str] | None = None) -> Route:
    """An explainable local heuristic. An explicit model choice is never substituted."""
    if vendor not in PRESETS or profile == "Custom":
        return Route(manual.strip().removeprefix(vendor + ":"), "Custom", "Selected model")
    if profile not in PROFILES:
        raise ValueError("Unknown model profile")
    reason = "Selected profile"
    if profile == "Auto":
        task = task.strip()
        if risk_level(task) > 0 or len(task.split()) > 22 or _COMPLEX.search(task):
            profile, reason = "Precision", "Multi-step or sensitive task"
        elif _SIMPLE.search(task) and len(task.split()) <= 7 and not re.search(r"\b(and|or|i|oraz)\b", task, re.I):
            profile, reason = "Fast", "Short navigation request"
        else:
            profile, reason = "Balanced", "Screen reading and everyday work"
    model = PRESETS[vendor][PROFILES.index(profile) - 1]
    if available is not None and model not in available:
        # A catalog refresh must never silently upgrade the user to a pricier tier.
        raise ValueError(f"{model} is absent from the current catalog. Choose a listed model in Models.")
    return Route(model, profile, reason)


def apply_profile(cfg, task: str, profile: str, available=None) -> Route:
    vendor, manual = split_spec(cfg.provider)
    route = select_model(vendor, task, profile, manual, available)
    cfg.provider = f"{vendor}:{route.model}"
    if cfg.decider == f"structured:{vendor}:{manual}":
        cfg.decider = "structured:" + cfg.provider
    if route.profile == "Precision":
        cfg.max_tokens = max(1600, cfg.max_tokens)
    elif route.profile == "Fast":
        cfg.max_edge = min(1024, cfg.max_edge)
    return route


async def vision_probe(cfg) -> str:
    """One explicit billed connectivity test. The random answer is only in the image."""
    from PIL import Image, ImageDraw

    colors = ["RED", "GREEN", "BLUE", "YELLOW"]
    expected = secrets.choice(colors)
    image = Image.new("RGB", (420, 240), "white")
    ImageDraw.Draw(image).rectangle((75, 40, 345, 200), fill=expected.lower())
    buf = io.BytesIO()
    image.save(buf, format="JPEG")
    frame = Frame(buf.getvalue(), image.width, image.height, 0)
    provider = get_provider(cfg.provider, cfg)
    message = Message("user", "What color is the large rectangle? Answer only RED, GREEN, BLUE or YELLOW.")
    start = time.monotonic()
    try:
        async with asyncio.timeout(60):
            answer = "".join([piece async for piece in provider.stream(
                [message], images=[frame], max_tokens=600
            )]).upper().strip(" \t\n\r.*\"'")
        if answer != expected:
            raise ProviderError("The model did not identify the test color. Check vision support or try another model.")
        return f"Vision check passed for {provider.name} in {time.monotonic() - start:.2f} s. No screen was shared."
    finally:
        await aclose_all()
