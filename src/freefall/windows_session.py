"""Desktop-specific consent and interruption policy shared by the GUI and CLI."""
from __future__ import annotations

import asyncio
import ctypes
import threading
from ctypes import wintypes

from .safety import KillSwitch


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("active", wintypes.HWND), ("focus", wintypes.HWND),
        ("capture", wintypes.HWND), ("menu", wintypes.HWND),
        ("moveSize", wintypes.HWND), ("caret", wintypes.HWND), ("rect", wintypes.RECT),
    ]


def _user32():
    user = ctypes.WinDLL("user32")
    user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GuiThreadInfo)]
    user.GetGUIThreadInfo.restype = wintypes.BOOL
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    return user


class _Confirmation(threading.Thread):
    """Keep the native modal loop isolated from the session's asyncio worker pool."""

    def __init__(self, action: str, reason: str, stop: KillSwitch):
        super().__init__(name="windows-confirmation", daemon=True)
        self.user = _user32()
        self.target = self._focus()
        self.action = action
        self.reason = reason
        self.stop = stop
        self.approved = False

    def _focus(self, thread=0):
        # A window can have several fields. Check the original focused control
        # as well as the top-level window when returning from the dialog.
        info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
        if self.user.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.active:
            return info.active, info.focus
        return None

    def owns(self, window) -> bool:
        return bool(window and self.is_alive() and self.user.GetWindowThreadProcessId(window, None) == self.native_id)

    def handles(self, kind: str) -> bool:
        if kind == "mouse_move":
            return self.is_alive()  # the user needs to reach the prompt
        dialog = self.user.GetForegroundWindow()
        if not self.owns(dialog):
            return False
        if kind == "mouse_down":
            # Low-level hooks run before a click can change the foreground.
            point, rect = wintypes.POINT(), wintypes.RECT()
            return bool(
                self.user.GetCursorPos(ctypes.byref(point))
                and self.user.GetWindowRect(dialog, ctypes.byref(rect))
                and rect.left <= point.x < rect.right and rect.top <= point.y < rect.bottom
            )
        return kind == "key_down"

    def run(self) -> None:
        try:
            if not self.target or self._focus() != self.target or "\x00" in self.action or self.stop.stopped:
                return
            text = f"Allow this action?\n\n{self.action}\n\n{self.reason}"
            # YESNOCANCEL (Esc cancels) | ICONWARNING | DEFBUTTON2 (No) | SETFOREGROUND | TOPMOST
            answer = self.user.MessageBoxW(None, text, "Voice-control-agent", 0x50133)
            self.approved = answer == 6
        except Exception:
            self.stop.trigger("confirmation failed")

    async def dismiss(self) -> None:
        # Cancelling an asyncio future does not dismiss a native modal dialog.
        # A locked desktop may refuse window access. Never hang shutdown.
        for _ in range(20):
            if not self.is_alive():
                return
            dialog = self._focus(self.native_id)
            if dialog and self.owns(dialog[0]):
                self.user.PostMessageW(dialog[0], 0x0010, 0, 0)  # WM_CLOSE, equivalent to Cancel
            await asyncio.sleep(0.05)


class WindowsSession:
    def __init__(self, stop: KillSwitch):
        self.stop = stop
        self._prompt: _Confirmation | None = None
        self.target = None

    def in_focus(self) -> bool:
        if self.target is None or self.confirming:
            return True
        from .window_target import matches
        return matches(self.target)

    @property
    def confirming(self) -> bool:
        return self._prompt is not None

    def user_input(self, kind: str) -> None:
        # Called from the hook thread. Stop even inside a drag or typing burst.
        # The monitor still handles double Escape while a dialog is open.
        prompt = self._prompt
        if prompt and prompt.handles(kind):
            return
        self.stop.trigger(f"user {kind}")

    async def confirm(self, cmd, verdict) -> bool:
        if self.stop.stopped:
            return False
        try:
            prompt = self._prompt = _Confirmation(cmd.raw, verdict.reason, self.stop)
            prompt.start()
            async with asyncio.timeout(60):
                while prompt.is_alive() and not self.stop.stopped:
                    await asyncio.sleep(0.05)
            if not prompt.approved or prompt._focus() != prompt.target:
                self.stop.trigger("confirmation refused or target changed")
            return not self.stop.stopped
        except Exception:
            self.stop.trigger("confirmation failed or timed out")
            return False
        finally:
            try:
                if self._prompt is not None and self._prompt.is_alive():
                    self.stop.trigger("confirmation cancelled")
                    await self._prompt.dismiss()
            finally:
                self._prompt = None

    async def watch(self, task: asyncio.Task, capturer, live: bool) -> None:
        # Cancel a pending microphone read, network request or wait too.
        while not self.stop.stopped:
            if not self.in_focus():
                self.stop.trigger("selected window lost focus")
                break
            if live and capturer.last_error:
                self.stop.trigger(f"screen capture failed: {capturer.last_error}")
                break
            await asyncio.sleep(0.05)
        # confirm() observes the stop flag itself. Let it dismiss its native
        # dialog before cancelling the session so shutdown cannot strand it.
        while self.confirming:
            await asyncio.sleep(0.05)
        task.cancel()
