"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""
from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageDraw, ImageStat

from ..types import DisplayGeometry

THUMB = (96, 60)


def mask_to_rects(
    img: Image.Image,
    display: DisplayGeometry | None,
    rects: list[tuple[int, int, int, int]],
    pad: int = 2,
) -> Image.Image:
    """Black out pixels outside `rects` (physical desktop x, y, w, h) while preserving geometry.

    Fails closed: an empty `rects` list returns an all-black image of the same size.
    """
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    if not rects or display is None or display.width_pt <= 0 or display.height_pt <= 0:
        return Image.new("RGB", rgb.size, (0, 0, 0))
    phys_w = display.width_pt * display.scale
    phys_h = display.height_pt * display.scale
    sx = rgb.width / phys_w
    sy = rgb.height / phys_h
    mask = Image.new("L", rgb.size, 0)
    draw = ImageDraw.Draw(mask)
    any_box = False
    for rx, ry, rw, rh in rects:
        if rw <= 0 or rh <= 0:
            continue
        x0 = max(0, int((rx - display.x) * sx) - pad)
        y0 = max(0, int((ry - display.y) * sy) - pad)
        x1 = min(rgb.width, int((rx + rw - display.x) * sx + 0.999) + pad)
        y1 = min(rgb.height, int((ry + rh - display.y) * sy + 0.999) + pad)
        if x1 > x0 and y1 > y0:
            draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=255)
            any_box = True
    if not any_box:
        return Image.new("RGB", rgb.size, (0, 0, 0))
    out = Image.new("RGB", rgb.size, (0, 0, 0))
    out.paste(rgb, mask=mask)
    return out


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    s = max_edge / long_edge
    return max(1, round(width * s)), max(1, round(height * s))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.Resampling.BILINEAR)


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


def _small_edit(previous: Image.Image, current: Image.Image, size: tuple[int, int]) -> bool:
    """Look for a few characters or a checkbox, without counting a blinking caret.

    Ignore faint noise, then convert the thumbnail contrast to the equivalent
    number of black-on-white pixels in the planner's image. A 2x20 caret falls
    below the 48-pixel threshold. This is a reaction hint, never verification.
    """
    histogram = ImageChops.difference(previous, current).histogram()
    contrast = sum(i * n for i, n in enumerate(histogram) if i >= 8)
    return contrast * size[0] * size[1] >= 48 * 255 * THUMB[0] * THUMB[1]


class ChangeGate:
    """Keep a frame when it differs enough from the last kept frame, or when
    `heartbeat_s` has passed so the model never works from a stale view."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None
        self._previous: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float, *, after_action: bool = False) -> tuple[bool, bool, float]:
        """Return (keep, changed, score)."""
        th = thumbnail(img)
        score = diff_score(self.last_thumb, th)
        changed = score >= self.threshold
        if after_action and not changed and self._previous is not None:
            # Compare the last *sample*, since a small difference from the
            # last kept frame may have been present before the action.
            changed = _small_edit(self._previous, th, img.size)
        self._previous = th
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if keep:
            self.last_thumb = th
            self.last_kept_t = t
        return keep, changed, score
