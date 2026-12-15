"""A conversation owns at most one independently interruptible desktop worker."""
from __future__ import annotations

import queue
import threading

from .decide.local import _fold
from .safety import KillSwitch


def stop_phrase(text: str) -> bool:
    return " ".join(_fold(text).strip(" \t\n.,!?…").split()) in {
        "stop", "stop now", "cancel", "stop working", "stop the task", "cancel task", "cancel the task",
        "anuluj", "anuluj zadanie", "przerwij", "przerwij zadanie", "zatrzymaj", "zatrzymaj zadanie",
    }


def _report(voice, text: str):
    if voice.kind in ("gpt_live", "realtime"):
        try:
            voice.results.put_nowait(text)
        except queue.Full:
            pass  # Feedback must never delay input cleanup.


class WorkSlot:
    """Keep audio on its own event loop. No worker may outlive the call's shutdown."""

    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._running = False
        self._stop = None
        self._idle = threading.Event()
        self._idle.set()

    def reserve(self) -> bool:
        with self._lock:
            if self._closed or self._stop is not None:
                return False
            self._stop = KillSwitch()
            return True

    def cancel(self, reason: str):
        with self._lock:
            if self._stop is not None:
                self._stop.trigger(reason)
                if not self._running:
                    self._stop = None

    def close(self):
        with self._lock:
            self._closed = True
        self.cancel("Conversation ended")
        self._idle.wait()

    def run(self, voice, task, output, parent_stop):
        with self._lock:
            if self._closed or not self._stop or self._running or parent_stop.stopped:
                return "Work cancelled."
            self._running = True
            self._idle.clear()
            stop = self._stop
        try:
            if task.kind == "run":
                _report(voice, "The approved desktop task is running." if task.live
                        else "The desktop preview is running. Input is disabled.")
            # No end event on the shared output queue. Only the call owns that event.
            state = task.result_state(output, stop, threading.Event())
            if stop.stopped:
                state = "Stopped"
            report = {
                "Completed": "The desktop agent reported completion. Ask the user to check the result.",
                "Previewed": "Preview ready. No input sent.",
                "Sent": "The approved shortcut was sent. Its effect is unknown.",
                "Stopped": "Desktop work stopped. Some actions may have already run.",
                "Timed out": "Desktop work timed out. Check the app before retrying.",
            }.get(state, "Desktop task incomplete. Check Activity for details.")
            if not parent_stop.stopped:
                _report(voice, report)
            return report
        finally:
            with self._lock:
                self._running = False
                self._stop = None
                self._idle.set()
