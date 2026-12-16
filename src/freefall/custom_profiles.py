"""User-defined application workflows and bilingual voice shortcuts.

Stored locally in ~/.freefall/custom-workflows.json. Custom shortcuts are
validated through the same Windows safety rules as built-in shortcuts so
destructive or system-level chords cannot be silently bound.
"""
from __future__ import annotations

import json
import ntpath
import re
import tempfile
from pathlib import Path

from .commands import Command, parse_line
from .decide.local import _fold
from .preferences import _PRIVATE
from .safety.gate import SafetyGate

_MAX_BYTES = 128 * 1024
_EXE_RE = re.compile(r"^[a-z0-9][a-z0-9._ -]{0,75}\.exe$", re.I)


def _directory(path: Path | None) -> Path:
    return Path(path) if path is not None else Path.home() / ".freefall"


def _file(path: Path | None) -> Path:
    return _directory(path) / "custom-workflows.json"


def _clean_text(value, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    s = " ".join(value.strip().split())
    if not s or len(s) > max_len or _PRIVATE.search(s):
        return ""
    if any(not c.isprintable() for c in s):
        return ""
    return s


def normalize_exe(exe: str) -> str:
    if not isinstance(exe, str):
        return ""
    s = exe.strip()
    if s == "*":
        return "*"
    base = ntpath.basename(s).lower()
    return base if _EXE_RE.fullmatch(base) else ""


def validate_chord(chord: str) -> str:
    """Validate and normalize a shortcut chord (e.g. 'ctrl+shift+p')."""
    if not isinstance(chord, str):
        raise ValueError("Invalid shortcut.")
    raw = chord.strip().lower().replace(" ", "")
    if not raw or len(raw) > 64:
        raise ValueError("Invalid shortcut length.")
    cmd = parse_line(f"press {raw}")
    if not isinstance(cmd, Command) or cmd.verb != "press":
        raise ValueError(f"Unsupported key combination: {chord}")
    gate = SafetyGate(windows=True)
    if gate.rule_check(cmd) is not None:
        raise ValueError("Destructive or system-level shortcuts cannot be added as local quick actions.")
    keys = set(cmd.args["keys"])
    alt = "option" in keys or "rightoption" in keys
    ctrl = "control" in keys or "rightcontrol" in keys
    if ({"cmd", "rightcmd"} & keys
            or (alt and bool({"tab", "escape", "f4", "space"} & keys))
            or (ctrl and "escape" in keys)
            or (alt and ctrl and "forwarddelete" in keys)):
        raise ValueError("Global Windows system shortcuts cannot be bound to an app profile.")
    return raw


def _validated(raw) -> dict[str, dict]:
    if not isinstance(raw, dict):
        return {}
    apps = raw.get("apps", raw if "version" not in raw else {})
    if not isinstance(apps, dict):
        return {}
    out: dict[str, dict] = {}
    for exe_key, entry in apps.items():
        exe = normalize_exe(exe_key)
        if not exe or not isinstance(entry, dict):
            continue
        name = _clean_text(entry.get("name") or ("Global" if exe == "*" else exe.removesuffix(".exe").title()), 48)
        templates: dict[str, str] = {}
        raw_tpl = entry.get("templates") or {}
        if isinstance(raw_tpl, dict):
            for title, prompt in raw_tpl.items():
                t = _clean_text(title, 60)
                p = _clean_text(prompt, 1000)
                if t and p:
                    templates[t] = p
        shortcuts: dict[str, list[str]] = {}
        raw_sc = entry.get("shortcuts") or {}
        if isinstance(raw_sc, dict):
            for chord, phrases in raw_sc.items():
                try:
                    norm = validate_chord(chord)
                except ValueError:
                    continue
                if isinstance(phrases, str):
                    phrases = [phrases]
                if not isinstance(phrases, list):
                    continue
                clean_phrases = []
                for ph in phrases:
                    cp = _clean_text(ph, 80)
                    if cp and cp not in clean_phrases:
                        clean_phrases.append(cp)
                if clean_phrases:
                    shortcuts[norm] = clean_phrases[:10]
        if templates or shortcuts:
            out[exe] = {"name": name or exe, "templates": templates, "shortcuts": shortcuts}
    return out


def load_custom_profiles(path: Path | None = None) -> dict[str, dict]:
    file = _file(path)
    try:
        with file.open("rb") as fh:
            raw = fh.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return {}
        return _validated(json.loads(raw))
    except (OSError, ValueError, RecursionError):
        return {}


def save_custom_profiles(apps: dict[str, dict], path: Path | None = None) -> dict[str, dict]:
    safe = _validated({"version": 1, "apps": apps})
    file = _file(path)
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent, delete=False)
    try:
        with temp:
            json.dump({"version": 1, "apps": safe}, temp, ensure_ascii=False, indent=2)
        Path(temp.name).replace(file)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return safe


def add_custom_workflow(exe: str, title: str, prompt: str, *, name: str = "", path: Path | None = None) -> dict[str, dict]:
    norm_exe = normalize_exe(exe)
    if not norm_exe:
        raise ValueError("Enter a valid executable name like code.exe (or * for all apps).")
    clean_title = _clean_text(title, 60)
    clean_prompt = _clean_text(prompt, 1000)
    if not clean_title or not clean_prompt:
        raise ValueError("Enter a valid workflow title and instructions without secrets or URLs.")
    data = load_custom_profiles(path)
    entry = data.setdefault(norm_exe, {
        "name": _clean_text(name, 48) or ("Global" if norm_exe == "*" else norm_exe.removesuffix(".exe").title()),
        "templates": {},
        "shortcuts": {},
    })
    if name:
        clean_name = _clean_text(name, 48)
        if clean_name:
            entry["name"] = clean_name
    entry["templates"][clean_title] = clean_prompt
    return save_custom_profiles(data, path)


def remove_custom_workflow(exe: str, title: str, path: Path | None = None) -> dict[str, dict]:
    norm_exe = normalize_exe(exe)
    data = load_custom_profiles(path)
    if norm_exe in data:
        data[norm_exe]["templates"].pop(title, None)
        if not data[norm_exe]["templates"] and not data[norm_exe]["shortcuts"]:
            data.pop(norm_exe, None)
        return save_custom_profiles(data, path)
    return data


def add_custom_shortcut(
    exe: str,
    chord: str,
    phrases: list[str],
    *,
    name: str = "",
    path: Path | None = None,
) -> dict[str, dict]:
    norm_exe = normalize_exe(exe)
    if not norm_exe:
        raise ValueError("Enter a valid executable name like code.exe (or * for all apps).")
    norm_chord = validate_chord(chord)
    clean_phrases = [cp for p in phrases if (cp := _clean_text(p, 80))]
    if not clean_phrases:
        raise ValueError("Provide at least one spoken phrase for the shortcut.")
    data = load_custom_profiles(path)
    entry = data.setdefault(norm_exe, {
        "name": _clean_text(name, 48) or ("Global" if norm_exe == "*" else norm_exe.removesuffix(".exe").title()),
        "templates": {},
        "shortcuts": {},
    })
    entry["shortcuts"][norm_chord] = list(dict.fromkeys(clean_phrases))[:10]
    return save_custom_profiles(data, path)


def remove_custom_shortcut(exe: str, chord: str, path: Path | None = None) -> dict[str, dict]:
    norm_exe = normalize_exe(exe)
    data = load_custom_profiles(path)
    if norm_exe in data:
        data[norm_exe]["shortcuts"].pop(chord.strip().lower().replace(" ", ""), None)
        if not data[norm_exe]["templates"] and not data[norm_exe]["shortcuts"]:
            data.pop(norm_exe, None)
        return save_custom_profiles(data, path)
    return data


def custom_templates_for(exe: str, path: Path | None = None) -> dict[str, str]:
    """Return custom workflow templates for `exe` plus any '*' global entries."""
    data = load_custom_profiles(path)
    out: dict[str, str] = {}
    if "*" in data:
        out.update(data["*"].get("templates", {}))
    norm = normalize_exe(exe)
    if norm and norm in data and norm != "*":
        out.update(data[norm].get("templates", {}))
    return out


def custom_shortcuts_for(exe: str, path: Path | None = None) -> dict[str, tuple[str, ...]]:
    data = load_custom_profiles(path)
    out: dict[str, tuple[str, ...]] = {}
    if "*" in data:
        for chord, phrases in data["*"].get("shortcuts", {}).items():
            out[chord] = tuple(phrases)
    norm = normalize_exe(exe)
    if norm and norm in data and norm != "*":
        for chord, phrases in data[norm].get("shortcuts", {}).items():
            out[chord] = tuple(phrases)
    return out


def custom_shortcut_for(exe: str, text: str, path: Path | None = None) -> tuple[str, tuple[str, ...]] | None:
    """Match a full spoken phrase against custom shortcuts for `exe` or '*'."""
    phrase = " ".join(_fold(text).split())
    if phrase.endswith((".", "!")):
        phrase = phrase[:-1].rstrip()
    if not phrase:
        return None
    for chord, phrases in custom_shortcuts_for(exe, path).items():
        if any(_fold(p) == phrase for p in phrases):
            return chord, phrases
    return None
