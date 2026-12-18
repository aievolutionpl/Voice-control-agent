"""Small Tk visualizer. Draw once, then move only the visible signal and cursors."""
from __future__ import annotations

import math
import time
import tkinter as tk

NAVY = "#091322"
MINT = "#2dd4bf"
SKY = "#38bdf8"


class Signal(tk.Canvas):
    """A decorative welcome wave or a live level meter with accessible text."""

    def __init__(self, parent, height=98, *, welcome=False, small=False):
        super().__init__(parent, bg=NAVY, height=height, width=32, bd=0,
                         highlightthickness=1, highlightbackground="#243d63")
        self.welcome, self.small = welcome, small
        self.phase = 0
        self.level = 0
        self.signal = [0.0] * (27 if small else 55)
        self.bars = []
        self.cursors = []
        self.last = None
        self.motion = True
        self.heading = "Voice workspace"
        self.detail = ""
        self.bind("<Configure>", self.layout)

    def layout(self, event):
        self.delete("all")
        w, h = event.width, event.height
        self.bars.clear()
        self.cursors.clear()
        self.mid = h / 2
        if self.welcome:
            for x in range(w // 2, w, 16):
                for y in range(9, h, 16):
                    self.create_rectangle(x, y, x + 1, y + 1, outline="", fill="#264569")
        left = w * (0.53 if self.welcome else 0.56)
        step = (w - left - 22) / len(self.signal)
        for i in range(len(self.signal)):
            x = left + i * step
            color = ("#719afa", "#72baff", "#6adcfa", MINT, "#6adcfa", "#72baff", "#a494ff")[
                i * 7 // len(self.signal)]
            line = self.create_line(x, self.mid, x, self.mid + 1, width=max(2, step * .56),
                                    fill=color, capstyle="round")
            self.bars.append((line, x))
        if self.welcome:
            for x, y, color in ((.56, .24, SKY), (.78, .69, MINT), (.91, .22, "#b6a0ff")):
                pointer = self.create_polygon(0, 0, 0, 0, 0, 0, outline=NAVY, width=1, fill=color)
                self.cursors.append((pointer, x * w, y * h))
        self.title = self.create_text(18, h * .38, text=self.heading, fill="white", anchor="w",
                                      font=("Segoe UI", 15 if self.welcome else 11, "bold"))
        self.sub = self.create_text(18, h * .68, text=self.detail, fill=MINT, anchor="w",
                                    font=("Segoe UI", 9))
        self.last = None
        self.draw()

    def update_signal(self, title, detail, level, motion, speaking=False):
        if not self.bars:
            return
        level = max(0, min(100, int(level)))
        key = title, detail, level, motion, speaking
        if self.last == key and (not motion or not (self.welcome or speaking or any(self.signal) or level)):
            return
        if title != self.heading:
            self.itemconfigure(self.title, text=title)
            self.heading = title
        if detail != self.detail:
            self.itemconfigure(self.sub, text=detail)
            self.detail = detail
        self.last = key
        self.motion = motion
        self.level = level
        self.phase = time.monotonic() * 2.8 if motion else 0.0
        self.signal = self.signal[1:] + [level / 100]
        self.draw(speaking)

    def draw(self, speaking=False):
        p = self.phase
        n = len(self.bars)
        for i, (line, x) in enumerate(self.bars):
            t = i / n
            if self.welcome or speaking:
                envelope = .33 + .67 * math.sin(math.pi * t) ** 2
                v = abs(math.sin(t * 16 + p) * .7 + math.sin(t * 39 - p * 1.3) * .3) * envelope
            elif self.motion:
                v = self.signal[i]
            else:
                v = .8 if t < self.level / 100 else 0
            amplitude = 1 + v * self.mid * .72
            self.coords(line, x, self.mid - amplitude, x, self.mid + amplitude)
        for i, (pointer, left, top) in enumerate(self.cursors):
            x = left + 6 * math.sin(p * .5 + i)
            y = top + 5 * math.sin(p * .75 + i * 2)
            self.coords(pointer, x, y, x + 19, y + 10, x + 10, y + 12, x + 6, y + 20)
