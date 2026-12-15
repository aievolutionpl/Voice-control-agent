"""Offline capture benchmarks. No desktop, input events, network or model calls.

Run with the project's Python from the checkout root. To compare revisions,
run this same file against each version of the installed freefall package.
"""
import asyncio
import inspect
import platform
import time
from statistics import median
from types import SimpleNamespace
from unittest.mock import patch

import mss
from PIL import Image

from freefall.capture import backends, windows
from freefall.capture.capturer import Capturer
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.types import DisplayGeometry, Frame


def processing(width: int, height: int, changing: bool) -> None:
    """Include MSS's buffer copy, Pillow conversion, resize, gate and any JPEG."""
    display = DisplayGeometry(1, 0, 0, width, height, 1)
    size = width * height * 4
    pattern = (bytes(range(256)) * ((size + 255) // 256))[:size]
    scenes = [pattern, pattern.translate(bytes(i // 2 for i in range(256)))]

    class Desktop:
        index = 0

        def grab(self, region):
            self.index ^= changing
            return mss.ScreenShot(bytearray(scenes[self.index]), region)

        def close(self):
            pass

    with (
        patch.object(backends, "sys", SimpleNamespace(platform="win32")),
        patch.object(windows, "ensure_dpi_awareness", return_value=None),
        patch.object(mss, "MSS", Desktop),
    ):
        backend = backends.MSSBackend()
        capture = Capturer(backend, display, SessionClock())
        times = []
        try:
            for _ in range(28):
                start = time.perf_counter()
                frame = capture.capture_once()
                times.append(1000 * (time.perf_counter() - start))
                if changing:
                    assert frame and frame.changed
        finally:
            backend.close()
    scene = "alternating" if changing else "unchanged"
    print(f"{width}x{height} {scene} (25 samples): {median(times[3:]):.2f} ms")


async def delivery() -> None:
    ring = FrameRing()
    loop = asyncio.get_running_loop()
    times = []

    def push():
        ring.push(Frame(b"x", 1, 1, loop.time()))

    for i in range(60):
        start = loop.time()
        loop.call_later((i % 15 + 1) / 1000, push)
        frame = await ring.wait_change_after(start, 1)
        assert frame is not None
        times.append(1000 * (loop.time() - frame.t))
    print(f"Frame delivery (60 samples): {median(times):.3f} ms")


async def reaction(**options) -> None:
    """Vary the timing of a synthetic change within a 250 ms capture interval."""
    class Desktop:
        name = "synthetic"
        color = "black"

        def grab(self, display, max_edge):
            return Image.new("RGB", (32, 32), self.color)

    times = []
    for offset_ms in range(10, 250, 20):
        screen, clock = Desktop(), SessionClock()
        capture = Capturer(screen, DisplayGeometry(1, 0, 0, 32, 32, 1), clock, fps=4, **options)
        capture.start()
        try:
            first = await capture.ring.wait_first(1)
            assert first is not None
            await asyncio.sleep(first.t + offset_ms / 1000 - clock.now())
            start = clock.now()
            screen.color = "white"
            changed = await capture.ring.wait_change_after(start, 1)
            assert changed is not None
            times.append(1000 * (clock.now() - start))
        finally:
            capture.stop()
    mode = "with extra sample" if options else "regular"
    print(f"Change to observation, {mode} (12 samples): {median(times):.2f} ms")


if __name__ == "__main__":
    print(platform.system(), platform.python_version(), "median timings")
    for w, h in [(1920, 1080), (3840, 2160)]:
        processing(w, h, False)
        processing(w, h, True)
    asyncio.run(delivery())
    asyncio.run(reaction())
    if "boost_after_action" in inspect.signature(Capturer).parameters:
        asyncio.run(reaction(boost_after_action=True))
