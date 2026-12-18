"""Lightweight session usage & estimated cost tracker for the desktop app."""
from __future__ import annotations

import threading
from dataclasses import dataclass

# Approximate USD per 1M tokens (input, output) for common presets when exact
# billing is not returned by the provider. Local / Codex / Demo default to 0.
_RATES_PER_M: dict[str, tuple[float, float]] = {
    "gpt-6-luna": (0.25, 1.00),
    "gpt-6.1-terra": (1.25, 5.00),
    "gpt-6.2-sol": (2.50, 10.00),
    "gpt-6.3-astra": (5.00, 15.00),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.8-flash": (0.30, 1.20),
    "gemini-4-carbon": (1.50, 6.00),
    "claude-haiku-5-5": (0.80, 4.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (15.00, 75.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-opus-5": (15.00, 75.00),
    "claude-fable-5.2": (5.00, 25.00),
    "claude-opus-4.6": (15.00, 75.00),
    "claude-sonnet-4.6": (3.00, 15.00),
    "claude-sonnet-4.5": (3.00, 15.00),
    "claude-haiku-4.5": (1.00, 5.00),
    "gpt-5.4": (2.50, 15.00),
    "gpt-5.3": (2.00, 10.00),
    "gpt-5.2": (1.75, 10.00),
    "gpt-5": (1.25, 10.00),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o": (2.50, 10.00),
    "gemini-4-neon": (1.50, 6.00),
    "gemini-3-pro-preview": (1.25, 10.00),
    "gemini-3-flash-preview": (0.25, 1.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.15, 0.60),
    "grok-4.7": (3.00, 15.00),
    "grok-4.1-fast": (0.20, 0.50),
    "grok-4": (3.00, 15.00),
    "qwen3-vl-235b-a22b-instruct": (0.90, 2.70),
    "qwen3-vl-32b-instruct": (0.40, 1.20),
    "qwen2.5-vl-72b-instruct": (0.40, 1.20),
    "glm-4.6v": (0.30, 0.90),
    "deepseek-v4.1-flash": (0.14, 0.28),
    "ui-tars-1.5-7b": (0.15, 0.30),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    if model.lower().endswith(":free"):
        return 0.0
    base = model.split("/", 1)[-1].split(":", 1)[0].lower()
    in_rate, out_rate = _RATES_PER_M.get(base, (0.0, 0.0))
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000


@dataclass
class SessionUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    reported_usd: float = 0.0
    estimated_usd: float = 0.0
    requests: int = 0

    def __post_init__(self):
        self._lock = threading.Lock()

    def record(self, *, model: str = "", input_tokens: int = 0, output_tokens: int = 0,
               reported_usd: float | None = None) -> None:
        with self._lock:
            if input_tokens or output_tokens or reported_usd is None:
                self.requests += 1
            self.input_tokens += max(0, int(input_tokens))
            self.output_tokens += max(0, int(output_tokens))
            if reported_usd is not None and reported_usd >= 0:
                self.reported_usd += float(reported_usd)
            elif model:
                self.estimated_usd += estimate_cost(model, max(0, int(input_tokens)), max(0, int(output_tokens)))

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def summary(self) -> str:
        with self._lock:
            if self.requests == 0 and self.total_tokens == 0 and self.reported_usd == 0:
                return ""
            tok = f"{self.total_tokens / 1000:.1f}k" if self.total_tokens >= 1000 else str(self.total_tokens)
            cost = self.reported_usd if self.reported_usd > 0 else self.estimated_usd
            prefix = "$" if self.reported_usd > 0 else "~$"
            return f"Session: {prefix}{cost:.4f} · {tok} tok"
