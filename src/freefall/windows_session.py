"""Desktop-specific consent and interruption policy shared by the GUI and CLI."""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes

from .safety import KillSwitch


def _ask(action: str, reason: str) -> bool:
    # Keep focus on the target app. Switching to a terminal to answer could
    # otherwise send the approved text or shortcut to a different window.
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = wintypes.HWND
    user.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    window = user.GetForegroundWindow()
    if not window or "\x00" in action:
        return False
    text = f"Zezwolić na wykonanie polecenia?\n\n{action}\n\n{reason}"
    # YESNO | ICONWARNING | DEFBUTTON2 (No) | SETFOREGROUND | TOPMOST
    answer = user.MessageBoxW(None, text, "Freefall", 0x50134)
    return answer == 6 and user.GetForegroundWindow() == window


class WindowsSession:
    def __init__(self, stop: KillSwitch):
        self.stop = stop
        self.confirming = False

    def user_input(self, kind: str) -> None:
        # Called from the hook thread. Stop even inside a drag or typing burst.
        # The monitor still handles double Escape while a dialog is open.
        if not self.confirming:
            self.stop.trigger(f"user {kind}")

    async def confirm(self, cmd, verdict) -> bool:
        if self.stop.stopped:
            return False
        self.confirming = True
        try:
            ok = await asyncio.to_thread(_ask, cmd.raw, verdict.reason)
            if not ok:
                self.stop.trigger("confirmation refused or target changed")
            return ok and not self.stop.stopped
        finally:
            self.confirming = False

    async def watch(self, task: asyncio.Task, capturer, live: bool) -> None:
        # Cancel a pending microphone read, network request or wait too.
        while not self.stop.stopped:
            if live and capturer.last_error:
                self.stop.trigger(f"screen capture failed: {capturer.last_error}")
                break
            await asyncio.sleep(0.05)
        task.cancel()
