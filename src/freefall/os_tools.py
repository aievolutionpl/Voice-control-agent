"""Safe cross-platform OS integration helpers: allowlisted app launching and window focus."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .decide.local import _fold

# Allowlisted desktop application specifications (canonical_id -> (display_name, aliases, candidates)).
# Only vetted local productivity/system apps can be launched directly without shell expansion.
_APP_SPECS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "chrome",
        "Google Chrome",
        ("chrome", "google chrome", "przegladarka chrome", "otworz chrome"),
        ("chrome.exe", "google-chrome", "chromium"),
    ),
    (
        "edge",
        "Microsoft Edge",
        ("edge", "microsoft edge", "msedge"),
        ("msedge.exe", "microsoft-edge"),
    ),
    (
        "firefox",
        "Mozilla Firefox",
        ("firefox", "mozilla firefox"),
        ("firefox.exe", "firefox"),
    ),
    (
        "explorer",
        "File Explorer",
        ("explorer", "file explorer", "windows explorer", "eksplorator", "eksplorator plikow"),
        ("explorer.exe", "xdg-open"),
    ),
    (
        "notepad",
        "Notepad",
        ("notepad", "notatnik", "edytor tekstu"),
        ("notepad.exe", "gedit", "kate"),
    ),
    (
        "calculator",
        "Calculator",
        ("calculator", "calc", "kalkulator"),
        ("calc.exe", "gnome-calculator", "kcalc"),
    ),
    (
        "settings",
        "Windows Settings",
        ("settings", "windows settings", "ustawienia", "ustawienia systemu"),
        ("ms-settings:", "gnome-control-center"),
    ),
    (
        "terminal",
        "Terminal",
        ("terminal", "windows terminal", "powershell", "konsola", "wiersz polecen"),
        ("wt.exe", "powershell.exe", "x-terminal-emulator", "gnome-terminal"),
    ),
    (
        "vscode",
        "Visual Studio Code",
        ("vscode", "vs code", "visual studio code", "code"),
        ("code.exe", "code"),
    ),
    (
        "taskmgr",
        "Task Manager",
        ("task manager", "taskmgr", "menedzer zadan", "menadzer zadan"),
        ("taskmgr.exe",),
    ),
    (
        "paint",
        "Paint",
        ("paint", "mspaint"),
        ("mspaint.exe",),
    ),
    (
        "snip",
        "Snipping Tool",
        ("snipping tool", "snip", "wycinanie", "narzedzie wycinanie"),
        ("SnippingTool.exe", "gnome-screenshot"),
    ),
)

_ALIAS_MAP: dict[str, tuple[str, str, tuple[str, ...]]] = {
    _fold(alias): (cid, label, bins)
    for cid, label, aliases, bins in _APP_SPECS
    for alias in aliases
}
_POLITE_LAUNCH = re.compile(r"^(?:open|launch|start|run|otworz|uruchom|odpal)\s+", re.I)


def resolve_app(query: str) -> tuple[str, str, tuple[str, ...]] | None:
    """Resolve a user or planner app name into an allowlisted spec, else None."""
    cleaned = " ".join(_fold(query).split()).strip(" .!\"'")
    if not cleaned:
        return None
    if cleaned in _ALIAS_MAP:
        return _ALIAS_MAP[cleaned]
    stripped = _POLITE_LAUNCH.sub("", cleaned).strip()
    if stripped in _ALIAS_MAP:
        return _ALIAS_MAP[stripped]
    return None


def list_supported_apps() -> list[str]:
    """Return canonical IDs of supported allowlisted applications."""
    return [cid for cid, _, _, _ in _APP_SPECS]


def _win32_common_paths(binary: str) -> list[Path]:
    paths: list[Path] = []
    if not binary.lower().endswith(".exe"):
        return paths
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "SystemRoot"):
        root = os.environ.get(env_key)
        if not root:
            continue
        base = Path(root)
        candidates = (
            base / binary,
            base / "System32" / binary,
            base / "Google" / "Chrome" / "Application" / binary,
            base / "Microsoft" / "Edge" / "Application" / binary,
            base / "Mozilla Firefox" / binary,
            base / "Programs" / "Microsoft VS Code" / binary,
        )
        for cand in candidates:
            if cand.is_file():
                paths.append(cand)
    return paths


def launch_app(query: str, *, dry_run: bool = False) -> str:
    """Launch an allowlisted desktop application without invoking a shell.

    Raises ValueError if *query* is not an allowlisted application or OSError if missing.
    """
    spec = resolve_app(query)
    if spec is None:
        supported = ", ".join(list_supported_apps())
        raise ValueError(f"Unsupported app {query!r}. Allowed: {supported}.")
    cid, label, bins = spec
    if dry_run:
        return f"Would launch {label} ({cid})."
    for target in bins:
        if target == "ms-settings:":
            if sys.platform == "win32" and hasattr(os, "startfile"):
                os.startfile(target)  # type: ignore[attr-defined]
                return f"Opened {label}."
            continue
        exe = shutil.which(target)
        if not exe and sys.platform == "win32":
            found = _win32_common_paths(target)
            if found:
                exe = str(found[0])
            elif target in {"explorer.exe", "notepad.exe", "calc.exe", "taskmgr.exe", "mspaint.exe", "SnippingTool.exe"}:
                exe = target
        if exe:
            subprocess.Popen(
                [exe],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
            return f"Launched {label}."
    raise FileNotFoundError(f"{label} is not installed or not found on PATH.")
