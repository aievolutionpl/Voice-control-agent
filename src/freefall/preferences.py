"""Local desktop preferences and opt-in task history. Never persist live mode or credentials."""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass
class Preferences:
    provider: str = "Demo offline"
    model: str = "demo"
    decider: str = "local"
    profile: str = "Auto"
    display: int = 0
    max_turns: int = 6
    max_seconds: int = 120
    max_edge: int = 1280
    fps: float = 4.0
    hints: bool = True
    local_stt: bool = False
    voice_mode: str = "GPT-Live"
    voice: str = "marin"
    live_voice: str = "gleam"
    pace: str = "Natural"
    guide_done: bool = False
    reduced_motion: bool = False
    realtime_model: str = "gpt-realtime-2.1"
    always_on_top: bool = False
    remember_history: bool = False
    confirm_every: bool = False
    mask_other_windows: bool = True
    remember_keys: bool = False
    global_hotkeys: bool = False
    language: str = "en"
    action_speed: str = "Balanced"
    guide_only: bool = False
    cdp_port: int = 9222
    show_cursors: bool = True
    background_badge: bool = True
    cursor_spotlight: bool = True
    voice_auto_run: bool = False
    windows_background: bool = False


_CHOICES = {
    "provider": {"Demo offline", "OpenRouter", "ChatGPT via Codex", "Claude via Claude Code",
                 "OpenAI", "Google Gemini", "Anthropic", "Ollama", "LM Studio", "Custom agent"},
    "decider": {"local", "jf", "structured"},
    "profile": {"Auto", "Fast", "Balanced", "Precision", "Astra", "Custom"},
    "voice_mode": {"GPT-Live", "OpenAI Realtime", "Selected model"},
    "pace": {"Natural", "Fast", "Patient"},
    "voice": {"marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse"},
    "realtime_model": {"gpt-realtime-2.1", "gpt-realtime-2.1-mini"},
    "language": {"en", "pl"},
    "action_speed": {"Deliberate", "Balanced", "Fast"},
}
_LIMITS = {"display": (0, 64), "max_turns": (1, 100), "max_seconds": (1, 3600),
           "max_edge": (128, 8192), "fps": (0.1, 60), "cdp_port": (1024, 65535)}
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+:/-]{0,159}")
# A conservative filter for pasted keys, URLs and prompts containing secrets.
# Ordinary prose can still be sensitive, so remembering tasks requires opt-in.
_PRIVATE = re.compile(
    r"://|\b(?:www\.|localhost:)|\b(?:sk[-_]|AIza|gh[pousr]_|github_pat_|hf_|xox[baprs]-|eyJ[\w-]+\.)"
    r"|\b(?:api[ _-]?key|password|passphrase|passwd|secret|token|authorization|bearer)\b"
    r"|[a-z0-9]{32,}", re.I,
)
_HISTORY_LIMIT = 12


def _validated(data) -> Preferences:
    prefs = Preferences()
    if not isinstance(data, dict):
        return prefs
    for field in fields(Preferences):
        key = field.name
        value = data.get(key)
        if key == "live_voice":
            from .audio.gpt_live import VOICES
            valid = isinstance(value, str) and value in VOICES
        elif key in _CHOICES:
            valid = isinstance(value, str) and value in _CHOICES[key]
        elif key == "model":
            valid = isinstance(value, str) and _MODEL.fullmatch(value) and not _PRIVATE.search(value)
        elif key in _LIMITS:
            low, high = _LIMITS[key]
            numeric = type(value) is int or (key == "fps" and type(value) is float)
            valid = numeric and low <= value <= high
        else:
            valid = type(value) is bool
        if valid:
            setattr(prefs, key, value)
    if prefs.provider == "Demo offline" or prefs.model == "demo":
        prefs.provider, prefs.model = "Demo offline", "demo"
    if prefs.profile == "Astra" and prefs.provider not in {"OpenAI", "OpenRouter"}:
        prefs.profile = "Auto"
    return prefs


def _directory(path: Path | None) -> Path:
    return Path(path) if path is not None else Path.home() / ".freefall"


def _read(file: Path):
    try:
        with file.open("rb") as stream:
            raw = stream.read(128 * 1024 + 1)
        return json.loads(raw) if len(raw) <= 128 * 1024 else None
    except (OSError, ValueError, RecursionError):
        return None


def _write(file: Path, data) -> None:
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Close before replacing on Windows. The old file survives interrupted writes.
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent, delete=False)
    try:
        with temp:
            json.dump(data, temp, ensure_ascii=False, allow_nan=False)
        Path(temp.name).replace(file)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def load_preferences(path: Path | None = None) -> Preferences:
    return _validated(_read(_directory(path) / "preferences.json"))


def save_preferences(prefs: Preferences, path: Path | None = None) -> None:
    safe = _validated(vars(prefs))
    _write(_directory(path) / "preferences.json", vars(safe))
    if not safe.remember_history:
        clear_history(path)


def _task(value) -> str:
    if not isinstance(value, str) or len(value) > 1000 or _PRIVATE.search(value):
        return ""
    if any(not c.isprintable() and c not in "\t\r\n" for c in value):
        return ""
    return value.strip()


def _history(path: Path | None) -> list[str]:
    data = _read(_directory(path) / "recent-tasks.json")
    if not isinstance(data, list):
        return []
    return list(dict.fromkeys(task for item in data if (task := _task(item))))[:_HISTORY_LIMIT]


def recent_tasks(path: Path | None = None) -> list[str]:
    return _history(path) if load_preferences(path).remember_history else []


def remember_task(text: str, path: Path | None = None) -> None:
    task = _task(text)
    if task and load_preferences(path).remember_history:
        recent = [item for item in _history(path) if item != task]
        _write(_directory(path) / "recent-tasks.json", [task, *recent][:_HISTORY_LIMIT])


def clear_history(path: Path | None = None) -> None:
    (_directory(path) / "recent-tasks.json").unlink(missing_ok=True)
