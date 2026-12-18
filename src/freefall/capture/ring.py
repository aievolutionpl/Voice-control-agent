"""Thread-safe ring buffer of timestamped frames with async waiting."""
from __future__ import annotations

import asyncio
import threading
from collections import deque

from ..types import Frame


class FrameRing:
    def __init__(self, size: int = 8):
        self._frames: deque[Frame] = deque(maxlen=size)
        self._lock = threading.Lock()
        self._seq = 0
        self.changes = 0
        self.last_changed_t: float | None = None
        self._waiters: dict[asyncio.Event, tuple[asyncio.AbstractEventLoop, float | None]] = {}
        self.capture_requested = threading.Event()

    def push(self, frame: Frame, *, seq: int | None = None) -> Frame:
        with self._lock:
            self._seq = self._seq + 1 if seq is None else seq
            frame.seq = self._seq
            self._frames.append(frame)
            if frame.changed:
                self.changes += 1
                self.last_changed_t = frame.t
            waiters = tuple(self._waiters.items())
        # A capture worker can publish from a different thread. Schedule the
        # notification on each reader's loop, outside the queue lock.
        for ready, (loop, _) in waiters:
            try:
                loop.call_soon_threadsafe(ready.set)
            except RuntimeError:
                if not loop.is_closed():
                    raise
        return frame

    def latest(self, n: int = 1) -> list[Frame]:
        with self._lock:
            return list(self._frames)[-n:] if n > 0 else []

    def newest(self) -> Frame | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    @property
    def seq(self) -> int:
        return self._seq

    def changed_after(self, t: float) -> Frame | None:
        """First kept frame marked changed with capture time > t."""
        with self._lock:
            for f in self._frames:
                if f.changed and f.t > t:
                    return f
        return None

    def awaiting_reaction(self, capture_t: float) -> bool:
        """Only samples started after a pending action can show its result."""
        with self._lock:
            return any(t is not None and t < capture_t for _, t in self._waiters.values())

    async def wait_for(self, predicate, timeout: float, poll: float | None = None, *,
                       action_t: float | None = None) -> Frame | None:
        """Wake on push. External predicates can also request periodic checks."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        ready = asyncio.Event()
        while True:
            ready.clear()
            with self._lock:
                for f in self._frames:
                    if predicate(f):
                        return f
                left = deadline - loop.time()
                if left <= 0:
                    return None
                # Check and subscribe atomically so a racing push cannot be lost.
                self._waiters[ready] = (loop, action_t)
                if action_t is not None:
                    self.capture_requested.set()
            try:
                async with asyncio.timeout(min(left, poll) if poll else left):
                    await ready.wait()
            except TimeoutError:
                pass  # check once more, including a push at the deadline
            finally:
                with self._lock:
                    del self._waiters[ready]

    async def wait_first(self, timeout: float = 5.0) -> Frame | None:
        return await self.wait_for(lambda f: True, timeout)

    async def wait_change_after(self, t: float, timeout: float) -> Frame | None:
        return await self.wait_for(lambda f: f.changed and f.t > t, timeout, action_t=t)
