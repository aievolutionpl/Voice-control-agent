"""Optional OS-encrypted secret storage using Windows Credential Manager."""
from __future__ import annotations

import ctypes as C
import sys
from ctypes import wintypes as W
from functools import cache

_PREFIX = "Voice-control-agent:"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168

KNOWN_ACCOUNTS = (
    "openai",
    "openrouter",
    "anthropic",
    "gemini",
    "openai-compatible",
    "typesafe",
    "voice_openai",
)


class _FILETIME(C.Structure):
    _fields_ = [("dwLowDateTime", W.DWORD), ("dwHighDateTime", W.DWORD)]


class _CREDENTIALW(C.Structure):
    _fields_ = [
        ("Flags", W.DWORD),
        ("Type", W.DWORD),
        ("TargetName", W.LPWSTR),
        ("Comment", W.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", W.DWORD),
        ("CredentialBlob", C.POINTER(C.c_ubyte)),
        ("Persist", W.DWORD),
        ("AttributeCount", W.DWORD),
        ("Attributes", C.c_void_p),
        ("TargetAlias", W.LPWSTR),
        ("UserName", W.LPWSTR),
    ]


@cache
def _advapi32():
    dll = C.WinDLL("advapi32", use_last_error=True)
    dll.CredWriteW.argtypes = [C.POINTER(_CREDENTIALW), W.DWORD]
    dll.CredWriteW.restype = W.BOOL
    dll.CredReadW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(_CREDENTIALW))]
    dll.CredReadW.restype = W.BOOL
    dll.CredDeleteW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD]
    dll.CredDeleteW.restype = W.BOOL
    dll.CredFree.argtypes = [C.c_void_p]
    dll.CredFree.restype = None
    return dll


def is_supported() -> bool:
    return sys.platform == "win32"


def _target(account: str) -> str:
    if account not in KNOWN_ACCOUNTS:
        raise ValueError(f"Unsupported credential account: {account}")
    return _PREFIX + account


def save_secret(account: str, secret: str) -> bool:
    """Persist `secret` in Windows Credential Manager. Empty string deletes it."""
    if not is_supported():
        return False
    target = _target(account)
    if not secret:
        return delete_secret(account)
    if "\x00" in secret or len(secret) > 2048:
        raise ValueError("Invalid secret format")
    raw = secret.encode("utf-8")
    buf = (C.c_ubyte * len(raw)).from_buffer_copy(raw)
    cred = _CREDENTIALW(
        Flags=0,
        Type=_CRED_TYPE_GENERIC,
        TargetName=target,
        Comment="Voice-control-agent API key",
        CredentialBlobSize=len(raw),
        CredentialBlob=buf,
        Persist=_CRED_PERSIST_LOCAL_MACHINE,
        AttributeCount=0,
        Attributes=None,
        TargetAlias=None,
        UserName=account,
    )
    return bool(_advapi32().CredWriteW(C.byref(cred), 0))


def load_secret(account: str) -> str:
    """Load `account` secret from Windows Credential Manager, or '' if absent."""
    if not is_supported():
        return ""
    target = _target(account)
    dll = _advapi32()
    ptr = C.POINTER(_CREDENTIALW)()
    if not dll.CredReadW(target, _CRED_TYPE_GENERIC, 0, C.byref(ptr)):
        return ""
    try:
        cred = ptr.contents
        if not cred.CredentialBlobSize or not cred.CredentialBlob:
            return ""
        raw = bytes(C.cast(cred.CredentialBlob, C.POINTER(C.c_ubyte * cred.CredentialBlobSize)).contents)
        return raw.decode("utf-8", errors="ignore")
    finally:
        dll.CredFree(ptr)


def delete_secret(account: str) -> bool:
    """Delete `account` from Windows Credential Manager."""
    if not is_supported():
        return False
    target = _target(account)
    dll = _advapi32()
    ok = bool(dll.CredDeleteW(target, _CRED_TYPE_GENERIC, 0))
    if not ok and C.get_last_error() == _ERROR_NOT_FOUND:
        return True
    return ok


def clear_all_secrets() -> None:
    """Remove all stored Voice-control-agent credentials."""
    if not is_supported():
        return
    for account in KNOWN_ACCOUNTS:
        try:
            delete_secret(account)
        except OSError:
            pass
