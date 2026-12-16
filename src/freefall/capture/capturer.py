"""Continuous change-gated capture loop on a background thread."""
from __future__ import annotations

import threading
import time
from typing import Callable

from PIL import Image

from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .gate import ChangeGate, encode_jpeg, mask_to_rects
from .ring import FrameRing


class Capturer:
    """Capture at `fps`, optionally sampling once between ticks after input.

    Only changed and heartbeat frames are encoded and pushed into the ring.
    """

    def __init__(
        self,
        backend,
        display: DisplayGeometry,
        clock: SessionClock,
        ring: FrameRing | None = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        gate: ChangeGate | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        boost_after_action: bool = False,
        mask_rects: Callable[[], list[tuple[int, int, int, int]]] | None = None,
    ):
        self.backend = backend
        self.display = display
        self.clock = clock
        self.ring = ring or FrameRing()
        self.fps = fps
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.gate = gate or ChangeGate()
        self.on_frame = on_frame
        self.boost_after_action = boost_after_action
        self.mask_rects = mask_rects
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = {"grabs": 0, "kept": 0, "errors": 0, "grab_ms": 0.0, "encode_ms": 0.0}
        self.last_error: str | None = None

    def capture_once(self) -> Frame | None:
        t = self.clock.now()
        t0 = time.monotonic()
        img: Image.Image = self.backend.grab(self.display, self.max_edge)
        masked = False
        if self.mask_rects is not None:
            img = mask_to_rects(img, self.display, self.mask_rects())
            masked = True
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        self.stats["grab_ms"] = round((t1 - t0) * 1000, 1)
        after_action = self.boost_after_action and self.ring.awaiting_reaction(t)
        keep, changed, score = self.gate.check(img, t, after_action=after_action)
        if not keep:
            # The screen still matches the newest kept frame: record that so the
            # observation clock measures real staleness, not gate hold time.
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t
            return None
        jpeg = encode_jpeg(img, self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - t1) * 1000, 1)
        self.stats["kept"] += 1
        frame = Frame(
            jpeg=jpeg,
            width=img.width,
            height=img.height,
            t=t,
            display=self.display,
            changed=changed,
            diff=round(score, 2),
            meta={
                "grab_ms": self.stats["grab_ms"],
                "encode_ms": self.stats["encode_ms"],
                "backend": self.backend.name,
                **({"masked": True} if masked else {}),
            },
        )
        self.ring.push(frame)
        if self.on_frame:
            self.on_frame(frame)
        return frame

    def _run(self) -> None:
        try:
            self._capture_loop()
        finally:
            close = getattr(self.backend, "close", None)
            if close:
                close()

    def _try_capture(self) -> None:
        try:
            self.capture_once()
        except Exception as exc:  # keep capturing; surface the last error
            self.stats["errors"] += 1
            self.last_error = str(exc)

    def _capture_loop(self) -> None:
        period = 1.0 / max(self.fps, 0.1)
        request = self.ring.capture_requested
        gap = 1.0 / 12  # extra samples must fit below 12 fps
        while not self._stop.is_set():
            request.clear()
            start = time.monotonic()
            self._try_capture()
            if self._stop.is_set():
                break
            deadline = start + period
            if self.boost_after_action and period >= 2 * gap and request.wait(deadline - time.monotonic()):
                # Coalesce the action watcher and planner's requests. Give the
                # foreground app a paint cycle, without shifting the next tick.
                sample = max(start + gap, time.monotonic() + 0.025)
                if sample <= deadline - gap and not self._stop.wait(sample - time.monotonic()):
                    self._try_capture()
            self._stop.wait(deadline - time.monotonic())

    def start(self) -> "Capturer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="freefall-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.ring.capture_requested.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
