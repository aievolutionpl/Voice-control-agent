"""Scrub credentials from text before it is shown or logged.

Provider errors can echo `?key=`, `Authorization: Bearer ...`, proxy URL
credentials, or raw API key values from environment variables.
"""

from __future__ import annotations

import os
import re

MARK = "[redacted]"
_SECRET_SUFFIXES = ("_API_KEY", "_KEY", "_TOKEN", "_SECRET")
_MIN_SECRET_LEN = 8
MAX_SCAN = 64 * 1024

_AUTH_SCHEMES = (
    r"(?:Token|ApiKey|API-Key|OAuth|Digest|Negotiate|Hawk|Mutual|HOBA"
    r"|MAC|HMAC|AWS4-HMAC-SHA256|SCRAM-SHA-[0-9]+)"
)
_TOKEN = re.compile(r"\S+")


def _scrub_url_credentials(match: re.Match[str]) -> str:
    token = match.group(0)
    start = token.find("://")
    if start < 0:
        return token
    at = token.rfind("@")
    if at < start + 3:
        return token
    return token[:start] + "://" + MARK + token[at:]


_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{6,}", re.I), r"\1 " + MARK),
    (re.compile(r"(authorization\"?\s*[:=]\s*\"?" + _AUTH_SCHEMES + r"\s+)[^\s\"',;&}]{6,}", re.I), r"\1" + MARK),
    (
        re.compile(
            r"(authorization\"?\s*[:=]\s*\"?)"
            r"(?!\s*(?:(?:Bearer|Basic)|" + _AUTH_SCHEMES + r")\b)[^\r\n\"']+",
            re.I,
        ),
        r"\1" + MARK,
    ),
    (
        re.compile(
            r"([?&;](?:key|api[_-]?key|apikey|access[_-]?token|token|secret|sig|signature"
            r"|x-amz-signature|x-amz-security-token|x-amz-credential|x-goog-signature|x-goog-credential)=)"
            r"[^&\s\"'<>]+",
            re.I,
        ),
        r"\1" + MARK,
    ),
    (
        re.compile(
            r"((?:x-goog-api-key|x-api-key|api[_-]?key|access[_-]?token|authorization)\"?\s*[:=]\s*\"?)"
            r"(?!Bearer\b|Basic\b|" + _AUTH_SCHEMES + r"\b)[^\s\"',;&}]{6,}",
            re.I,
        ),
        r"\1" + MARK,
    ),
    (re.compile(r"\b(?:sk|rk|pk)-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_\-]{12,}"), MARK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), MARK),
]


def _configured_secrets(extra: tuple[str, ...] = ()) -> list[str]:
    vals: set[str] = set()
    for name, value in os.environ.items():
        if name.endswith(_SECRET_SUFFIXES) and value and len(value.strip()) >= _MIN_SECRET_LEN:
            vals.add(value.strip())
    for item in extra:
        if item and len(item.strip()) >= _MIN_SECRET_LEN:
            vals.add(item.strip())
    return sorted(vals, key=len, reverse=True)


def redact(text: str, *, extra: tuple[str, ...] = ()) -> str:
    """Scrub secret values, auth headers, and query tokens from `text`."""
    if not text:
        return ""
    s = text[:MAX_SCAN]
    for secret in _configured_secrets(extra):
        s = s.replace(secret, MARK)
    s = _TOKEN.sub(lambda m: _scrub_url_credentials(m) if "://" in m.group(0) and "@" in m.group(0) else m.group(0), s)
    for pattern, repl in _PATTERNS:
        s = pattern.sub(repl, s)
    return s


def error_text(exc: BaseException | str, limit: int = 300) -> str:
    """Compact redacted error string safe for logs and overlays."""
    msg = redact(str(exc))
    if isinstance(exc, BaseException):
        head = f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__
    else:
        head = msg
    return head[:limit]
