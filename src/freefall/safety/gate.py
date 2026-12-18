"""Safety gate: allow / confirm / deny every command before it runs.

Order of checks:
1. Hard deny rules (dangerous shell text, obfuscated Windows/POSIX shells,
   interpreter-executed fetches, starting another agent unconfirmed, unsupported
   control chars, non-allowlisted `launch`).
2. Always-confirm rules (key combos that delete, quit, close, send, or tamper
   with Defender/firewall; multiline typing; Return in chat/search fields).
3. Decider `risk` score for mutating commands, with a timeout; the offline
   heuristic answers if the decider is slow or fails.
A low risk score never overrides rules 1-2.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..commands import WEB_MUTATING, Command
from ..decide import base as q
from ..decide.base import Answer, Decider
from ..decide.local import LocalDecider
from ..types import Frame
from .terminal import ask_line

DENY_TEXT = re.compile(
    r"(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{|"
    r"(?:curl|wget)[^|\r\n]*\|\s*(?:env\s+)?(?:ba|da|z|k|fi|a)?sh\b|"
    r"(?:curl|wget)[^|\r\n]*\|\s*(?:python[0-9.]*|node|ruby|perl)\b|"
    r"\bdiskutil\s+erase|csrutil\s+disable)",
    re.I,
)

# Windows destructive commands + obfuscated forms (#607, #460)
WINDOWS_DENY_TEXT = re.compile(
    r"\b(?:remove-item|clear-disk|format-volume|diskpart|invoke-expression|iex|stop-computer|restart-computer)\b"
    r"|\b(?:del|erase|rmdir|rd)\s+/[fsq]"
    r"|\bformat\s+[a-z]:"
    r"|\bshutdown(?:\.exe)?\s+[/\-]"
    r"|\bvssadmin(?:\.exe)?\s+delete\s+shadows\b"
    r"|\bcipher(?:\.exe)?\s+/w"
    r"|\bbcdedit(?:\.exe)?\s+/(?:set|deletevalue|delete)\b"
    r"|\breg(?:\.exe)?\s+delete\b"
    r"|\btakeown(?:\.exe)?\s+/f\b"
    r"|\bcertutil(?:\.exe)?\s+-urlcache\b"
    r"|\b(?:powershell|pwsh)(?:\.exe)?\b[^\r\n]*(?:\s-(?:e|en|enc|encodedcommand)\b|\biex\b|\binvoke-expression\b)"
    r"|\bstart-process\b[^\r\n]*\b(?:powershell|pwsh|cmd|mshta|wscript|cscript|rundll32|regsvr32)\b"
    r"|(?:iwr|irm|invoke-webrequest|invoke-restmethod|curl(?:\.exe)?|wget(?:\.exe)?)[^\r\n]*\|[^\r\n]*\b(?:iex|invoke-expression|powershell|pwsh|cmd|python|node|sh|bash)\b",
    re.I,
)

WINDOWS_ASKS_TEXT = re.compile(
    r"\b(?:set-mppreference|add-mppreference|remove-mppreference)\b"
    r"|\bsc(?:\.exe)?\s+(?:stop|config|delete)\s+windefend\b"
    r"|\bnetsh(?:\.exe)?\s+advfirewall\s+set\b[^\r\n]*\bstate\s+off\b",
    re.I,
)

_STARTS_FREEFALL = re.compile(
    r"(?:^|[;&|]\s*|\s)(?:freefall|voice-control-agent)(?:\.exe|\.cmd)?\s+(?:run|serve|connect)\b([^\r\n]*)",
    re.I,
)
_ANSI_C_ESCAPE = re.compile(r"\$'[^']*\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|[0-7]{1,3})[^']*'")
_CARET = re.compile(r"\^(.)")
_CMD_QUOTE_CARET = re.compile(r'"([^"\r\n]*)"')
_PS_BACKTICK = re.compile(r"`([A-Za-z0-9_.\-/\\:])")
_LINE_CONT = re.compile(r"(?:\\|\^|`)\r?\n\s*")

WINDOWS_CONFIRM = [
    {"option", "f4"}, {"control", "f4"}, {"control", "w"}, {"control", "q"},
    {"control", "x"}, {"forwarddelete"}, {"shift", "forwarddelete"},
    {"cmd", "r"}, {"cmd", "l"}, {"cmd", "x"},
    {"control", "return"}, {"option", "s"},
]
CONFIRM_COMBOS = [
    {"cmd", "delete"},
    {"cmd", "shift", "delete"},
    {"cmd", "option", "delete"},
    {"cmd", "q"},
    {"cmd", "option", "escape"},
    {"cmd", "control", "q"},
]
CLOSE_COMBOS = [
    {"cmd", "q"},
    {"cmd", "option", "escape"},
    {"option", "f4"},
    {"control", "f4"},
    {"control", "w"},
    {"control", "q"},
]
SAFE_KEYS = {"up", "down", "left", "right", "tab", "escape", "pageup", "pagedown", "home", "end", "space"}
SAFE_COMBOS = [
    {"cmd", "l"}, {"cmd", "t"}, {"cmd", "f"}, {"cmd", "c"}, {"cmd", "a"}, {"cmd", "z"},
    {"cmd", "space"}, {"cmd", "tab"}, {"cmd", "shift", "t"}, {"cmd", "r"}, {"cmd", "["}, {"cmd", "]"},
    {"cmd", "="}, {"cmd", "-"}, {"shift", "tab"}, {"cmd", "shift", "tab"}, {"control", "tab"},
]
CHECK_VERBS = {"click", "double", "drag", "type", "press"}
_SEND_FIELD_HINT = re.compile(
    r"\b(?:chat|message|reply|comment|search|query|address|url|prompt|composer|send\s+to)\b",
    re.I,
)
TYPED_LINE_CAP = 2048


def join_continuations(text: str) -> str:
    """Collapse trailing shell line continuations (backslash, caret, backtick)."""
    return _LINE_CONT.sub(" ", text)


def normalize_for_deny(text: str) -> str:
    """Unquote simple tokens and strip POSIX backslash escapes before letters/digits/.-/."""
    s = re.sub(r"""(['"])([\w./-]*)\1""", r"\2", text)
    return re.sub(r"\\(?=[A-Za-z0-9./-])", "", s)


def _windows_caret_reading(text: str) -> str:
    """Simulate cmd.exe caret-escape decoding for Windows obfuscation detection."""
    s = _CMD_QUOTE_CARET.sub(lambda m: m.group(1), text)
    return _CARET.sub(r"\1", s)


def normalize_windows_for_deny(text: str) -> str:
    """Strip PowerShell backticks and inline empty/single-word quotes used to split command names."""
    s = _PS_BACKTICK.sub(r"\1", text)
    s = re.sub(r"""(['"])([A-Za-z0-9_.\-/:]*)\1""", r"\2", s)
    return s


def windows_deny(text: str) -> bool:
    """Check raw + caret-decoded + backtick/quote-collapsed Windows shell text."""
    variants = {
        text,
        join_continuations(text),
        _windows_caret_reading(text),
        normalize_windows_for_deny(text),
        normalize_windows_for_deny(_windows_caret_reading(join_continuations(text))),
    }
    return any(WINDOWS_DENY_TEXT.search(v) for v in variants)


def windows_asks(text: str) -> bool:
    variants = {
        text,
        _windows_caret_reading(text),
        normalize_windows_for_deny(text),
    }
    return any(WINDOWS_ASKS_TEXT.search(v) for v in variants)


def starts_freefall_agent(text: str) -> str | None:
    m = _STARTS_FREEFALL.search(text)
    if not m:
        return None
    flags = m.group(1).lower()
    if "--yes-live" in flags or "--no-confirm" in flags:
        return "deny"
    return "confirm"


def ansi_c_spells_command(text: str) -> bool:
    return bool(_ANSI_C_ESCAPE.search(text))


def return_may_send(context: str) -> bool:
    return bool(_SEND_FIELD_HINT.search(context or ""))


@dataclass
class Verdict:
    action: str  # allow | confirm | deny
    reason: str = ""
    risk: float | None = None  # normalized 0..1
    decision_ms: float | None = None
    backend: str = ""


def normalized_score(a: Answer, levels: int) -> float | None:
    if a.score is None:
        return None
    s = float(a.score)
    if levels > 1:
        s = s / (levels - 1)
    return max(0.0, min(1.0, s))


class SafetyGate:
    def __init__(
        self,
        decider: Decider | None = None,
        *,
        threshold: float = 0.6,
        timeout_s: float = 2.5,
        mode: str = "mutating",
        levels: int = 5,
        confirm: Callable[[Command, Verdict], Awaitable[bool]] | None = None,
        live: bool = False,
        windows: bool = False,
        confirm_every: bool = False,
        confirmations: bool = True,
    ):
        self.decider = decider
        self.fallback = LocalDecider()
        self.threshold = threshold
        self.timeout_s = timeout_s
        self.mode = mode
        self.levels = levels
        self.confirm = confirm
        self.live = live
        self.windows = windows
        self.confirm_every = confirm_every
        self.confirmations = confirmations
        self.held: set[str] = set()
        self.typed_line: str = ""

    def text_rules(self, text: str) -> Verdict | None:
        joined = join_continuations(text)
        if (
            DENY_TEXT.search(normalize_for_deny(text))
            or (joined != text and DENY_TEXT.search(normalize_for_deny(joined)))
            or (self.windows and windows_deny(text))
        ):
            return Verdict("deny", "dangerous shell text")
        agent = starts_freefall_agent(text)
        if agent == "deny":
            return Verdict("deny", "starts another agent with confirmations disabled")
        if self.windows and windows_asks(text):
            return Verdict("confirm", "modifies Windows Defender or firewall settings")
        if agent == "confirm":
            return Verdict("confirm", "starts another agent process")
        if ansi_c_spells_command(text):
            return Verdict("confirm", "ANSI-C escaped command text")
        return None

    def rule_check(self, cmd: Command) -> Verdict | None:
        if cmd.verb == "type":
            v = self.text_rules(cmd.args["text"])
            if v is not None:
                return v
        if cmd.verb == "web":
            op = cmd.args.get("op", "")
            if op == "fill":
                v = self.text_rules(cmd.args.get("text", ""))
                if v is not None:
                    return v
            if op == "close_tab":
                return Verdict("confirm", "closing browser tab")
            return None
        if self.windows:
            # A native confirmation dialog moves focus and the pointer. Never
            # open it with a synthetic modifier or mouse button still held.
            if cmd.verb == "hold":
                return Verdict("deny", "use a single press or drag on Windows")
            if cmd.verb == "type":
                text = cmd.args["text"]
                if any(ord(c) < 32 and c not in "\r\n\t" for c in text):
                    return Verdict("deny", "unsupported control character")
                if any(c in text for c in "\r\n\t"):
                    return Verdict("confirm", "typing Enter or Tab may submit or change focus")
        if cmd.verb == "launch":
            from ..os_tools import resolve_app

            spec = resolve_app(cmd.args.get("text", ""))
            if spec is None:
                return Verdict("deny", "only allowlisted desktop apps can be launched")
            if spec[0] == "terminal":
                return Verdict("confirm", "launching terminal shell")
            return None
        if cmd.verb == "drag" or (cmd.verb == "hold" and cmd.args["key"] != "mouse"):
            return Verdict("confirm", "persistent input or drag")
        if cmd.verb == "press":
            keys = {
                k.removeprefix("right") if k.startswith("right") and k != "right" else k
                for k in cmd.args["keys"]
            }
            if self.held:
                keys = keys | {
                    k.removeprefix("right") if k.startswith("right") and k != "right" else k
                    for k in self.held if k != "mouse"
                }
            if {"cmd", "v"} <= keys or {"control", "v"} <= keys:
                return Verdict("confirm", "clipboard contents are unknown")
            if any(c <= keys for c in CONFIRM_COMBOS) or (self.windows and any(c <= keys for c in WINDOWS_CONFIRM)):
                return Verdict("confirm", f"irreversible key combo {'+'.join(cmd.args['keys'])}")
        return None

    def needs_risk_check(self, cmd: Command) -> bool:
        if self.mode != "off" and cmd.verb == "hold" and cmd.args.get("key") == "mouse":
            return True
        if cmd.verb == "web":
            return self.mode != "off" and cmd.args.get("op") in WEB_MUTATING
        if self.mode == "off" or cmd.verb not in CHECK_VERBS:
            return False
        if cmd.verb == "press":
            keys = set(cmd.args["keys"])
            if self.windows:
                return not keys <= SAFE_KEYS
            return not (keys <= SAFE_KEYS or keys in SAFE_COMBOS)
        return True

    async def risk(self, cmd: Command, frame: Frame | None, context: str) -> tuple[float | None, float, str]:
        question = q.risk(self.levels)
        text = f"Proposed action: {cmd.raw}\n{context}".strip()
        images = [frame] if frame is not None else []
        t0 = time.perf_counter()
        answers = None
        backend = ""
        if self.decider is not None:
            try:
                answers = await asyncio.wait_for(
                    self.decider.decide([question], text=text, images=images), timeout=self.timeout_s
                )
                if len(answers) != 1 or answers[0].score is None:
                    raise ValueError("missing risk decision")
                backend = answers[0].backend or getattr(self.decider, "name", "decider")
            except Exception as exc:
                answers = None
                backend = f"local (decider failed: {type(exc).__name__})"
        if answers is None:
            answers = await self.fallback.decide([question], text=text)
            backend = backend or "local"
        ms = (time.perf_counter() - t0) * 1000
        return normalized_score(answers[0], self.levels), ms, backend

    async def assess(self, cmd: Command, frame: Frame | None = None, context: str = "") -> Verdict:
        v = self.rule_check(cmd)
        if v is not None and v.action == "deny":
            return v
        if (
            v is None
            and cmd.verb == "press"
            and cmd.args.get("keys") == ["return"]
            and return_may_send(context)
        ):
            v = Verdict("confirm", "Return in a chat, search or form field may submit or send")
        web_mut = cmd.verb == "web" and cmd.args.get("op") in WEB_MUTATING
        if self.confirm_every and v is None and (cmd.verb in CHECK_VERBS | {"move", "scroll", "hold", "launch"} or web_mut):
            return Verdict("confirm", "manual approval for each action")
        if v is None and self.needs_risk_check(cmd):
            score, ms, backend = await self.risk(cmd, frame, context)
            if score is not None and score >= self.threshold:
                v = Verdict("confirm", f"risk {score:.2f} >= {self.threshold}", score, ms, backend)
            else:
                v = Verdict("allow", "", score, ms, backend)
        return v or Verdict("allow")

    async def check(self, cmd: Command, frame: Frame | None = None, context: str = "") -> Verdict:
        return await self.finalize(cmd, await self.assess(cmd, frame, context))

    def _closes(self, cmd: Command) -> bool:
        if cmd.verb == "web" and cmd.args.get("op") == "close_tab":
            return True
        if cmd.verb == "press":
            keys = {
                k.removeprefix("right") if k.startswith("right") and k != "right" else k
                for k in cmd.args["keys"]
            } | {
                k.removeprefix("right") if k.startswith("right") and k != "right" else k
                for k in self.held if k != "mouse"
            }
            return any(c <= keys for c in CLOSE_COMBOS)
        return False

    def _line_check(self, cmd: Command) -> Verdict | None:
        enters = (cmd.verb == "press" and "return" in cmd.args.get("keys", [])) or (
            cmd.verb == "type" and any(c in cmd.args["text"] for c in "\r\n")
        )
        if not enters or not self.typed_line:
            return None
        full = self.typed_line + (cmd.args["text"] if cmd.verb == "type" else "")
        return self.text_rules(full)

    def _track_line(self, cmd: Command) -> None:
        if cmd.verb == "type":
            txt = cmd.args["text"]
            if "\n" in txt or "\r" in txt:
                self.typed_line = re.split(r"[\r\n]", txt)[-1][-TYPED_LINE_CAP:]
            else:
                self.typed_line = (self.typed_line + txt)[-TYPED_LINE_CAP:]
        elif cmd.verb == "press":
            keys = cmd.args.get("keys", [])
            if "return" in keys:
                if not self.typed_line.endswith("\\"):
                    self.typed_line = ""
            elif keys == ["delete"]:
                self.typed_line = self.typed_line[:-1]

    def ordered_verdict(self, cmd: Command, v: Verdict) -> Verdict:
        if v.action == "allow" and (cmd.verb == "hold" or (
            self.held and cmd.verb in CHECK_VERBS | {"move", "scroll"}
        )):
            return Verdict("confirm", "held input: " + ", ".join(sorted(self.held)) if self.held else "hold mouse")
        if v.action == "allow":
            again = self.rule_check(cmd)
            if again is not None and again.action != "allow":
                return Verdict(again.action, again.reason, v.risk, v.decision_ms, v.backend)
        line_v = self._line_check(cmd)
        if line_v is not None and v.action != "deny" and (line_v.action == "deny" or v.action == "allow"):
            return Verdict(line_v.action, line_v.reason + " (across typed line)", v.risk, v.decision_ms, v.backend)
        if v.action == "confirm" and not self.confirmations and not self._closes(cmd):
            return Verdict("allow", v.reason + " (confirmations off)", v.risk, v.decision_ms, v.backend)
        return v

    async def finalize(self, cmd: Command, v: Verdict) -> Verdict:
        """Ask the user for confirmation in command order."""
        v = self.ordered_verdict(cmd, v)
        if v.action == "confirm" and self.live:
            ok = False
            if self.confirm is not None:
                try:
                    ok = await self.confirm(cmd, v)
                except Exception:
                    ok = False
            if ok:
                v.action, v.reason = "allow", v.reason + " (confirmed by user)"
            else:
                v.action, v.reason = "deny", v.reason + " (not confirmed)"
        if v.action != "deny":
            if cmd.verb == "hold":
                self.held.add(cmd.args["key"])
            elif cmd.verb == "release":
                if cmd.args["key"] == "all":
                    self.held.clear()
                else:
                    self.held.discard(cmd.args["key"])
            self._track_line(cmd)
        return v


async def terminal_confirm(cmd: Command, verdict: Verdict) -> bool:
    prompt = f"\n[confirm] {cmd.raw}  ({verdict.reason}). Run it? [y/N] "
    try:
        answer = await asyncio.wait_for(asyncio.to_thread(ask_line, prompt), timeout=60)
    except Exception:
        return False
    return answer.strip().lower() in {"y", "yes"}
