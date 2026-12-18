"""Instant commands: deterministic local desktop grammar resolved before any model call.

Matches simple navigation, scroll, zoom, tab switch, click, and shortcut phrases
and translates them directly into standard Freefall command lines that still run
through SafetyGate and Executor.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from .act.keys import parse_combo
from .commands import MAX_TYPE_CHARS

quote = json.dumps

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
PAGE_FRACTION = 0.85
MAX_PAGES = 10

_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]",
    re.I,
)
_POLITE = re.compile(r"^(?:please\s+|hey\s+freefall[,\s]+|freefall[,\s]+|can you\s+|could you\s+)+", re.I)
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
_PRESS = re.compile(r"^(?:press|hit)\s+(.+)$", re.I)
_TYPE = re.compile(r"^type\s+(.+)$", re.I)
_REPEAT = re.compile(r"^(?:(a\s+little\s+more|less|half)|(?:scroll\s+)?(?:again|more))$", re.I)


@dataclass(frozen=True)
class Intent:
    kind: str  # scroll | page | tab | zoom | click | press | type | repeat
    value: str = ""
    amount: int = 0


def _clean_phrase(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").strip()
    s = _POLITE.sub("", s).strip()
    s = _PLEASE_SUFFIX.sub("", s).strip()
    return s.rstrip(".!")


def parse_instant(text: str) -> Intent | None:
    """Return an instant Intent if `text` is an unambiguous simple command, else None."""
    s = _clean_phrase(text)
    if not s or len(s) > 120:
        return None
    if m := _TYPE.match(s):
        body = m.group(1).strip()
        if len(body) >= 2 and body[0] == body[-1] and body[0] in ('"', "'"):
            body = body[1:-1]
        if body and len(body) <= MAX_TYPE_CHARS and not _TASKY.search(s):
            return Intent("type", value=body)
        return None
    if m := _ZOOM.match(s):
        return Intent("zoom", value=m.group(1).lower())
    if _TASKY.search(s):
        return None
    if m := _SCROLL.match(s):
        direction = m.group(1).lower()
        count = int(m.group(2)) if m.group(2) else (1 if m.group(3) and "little" in m.group(3).lower() else 6 if m.group(3) and "lot" in m.group(3).lower() else DEFAULT_NOTCHES)
        count = max(1, min(MAX_NOTCHES, count))
        return Intent("scroll", value=direction, amount=count)
    if m := _PAGE_SCROLL.match(s):
        direction = m.group(1).lower()
        if m.group(2):
            return Intent("page", value=direction, amount=0)
        raw = m.group(3).lower()
        pages = _NUM.get(raw) or int(raw)
        return Intent("page", value=direction, amount=max(1, min(MAX_PAGES, pages)))
    if m := _PAGE_KEY.match(s):
        return Intent("press", value=f"page{m.group(1).lower()}")
    if _ANOTHER_PAGE.match(s):
        return Intent("repeat", value="page", amount=1)
    if m := _TAB.match(s):
        return Intent("tab", value="next" if m.group(1).lower() == "next" else "prev")
    if m := _CLICK.match(s):
        kind = (m.group(1) or "left").lower()
        return Intent("click", value=kind)
    if m := _PRESS.match(s):
        raw_combo = m.group(1).strip().lower().replace(" plus ", "+").replace(" and ", "+").replace(" ", "+")
        try:
            keys = parse_combo(raw_combo)
            return Intent("press", value="+".join(keys))
        except ValueError:
            return None
    if m := _REPEAT.match(s):
        return Intent("repeat", value="half" if m.group(1) else "same")
    return None


def plan_instant(
    intent: Intent,
    width: int,
    height: int,
    pointer: tuple[int, int] | None = None,
    *,
    windows: bool = True,
    last_scroll_dy: int | None = None,
) -> list[str]:
    """Translate an Intent into executable Freefall command lines."""
    px, py = pointer if pointer is not None else (width // 2, height // 2)
    mod = "ctrl" if windows else "cmd"
    if intent.kind == "scroll":
        dy = intent.amount * NOTCH_PX * (1 if intent.value == "up" else -1)
        return [f"scroll {px} {py} 0 {dy}"]
    if intent.kind == "page":
        step = round(height * PAGE_FRACTION)
        mag = step // 2 if intent.amount == 0 else step * intent.amount
        dy = mag if intent.value == "up" else -mag
        return [f"scroll {px} {py} 0 {dy}"]
    if intent.kind == "tab":
        return ["press ctrl+tab" if intent.value == "next" else "press ctrl+shift+tab"]
    if intent.kind == "zoom":
        return [f"press {mod}+=" if intent.value == "in" else f"press {mod}+-"]
    if intent.kind == "click":
        if intent.value == "double":
            return [f"double {px} {py}"]
        if intent.value == "right":
            return [f"click {px} {py} right"]
        return [f"click {px} {py}"]
    if intent.kind == "press":
        return [f"press {intent.value}"]
    if intent.kind == "type":
        return [f"type {quote(intent.value)}"]
    if intent.kind == "repeat":
        if last_scroll_dy:
            dy = round(last_scroll_dy * 0.5) if intent.value == "half" else last_scroll_dy
            return [f"scroll {px} {py} 0 {dy or last_scroll_dy}"]
        if intent.value == "page":
            return [f"scroll {px} {py} 0 {-round(height * PAGE_FRACTION)}"]
    return []
