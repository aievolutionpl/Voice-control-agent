"""Transparent on-screen guidance overlay and Skydive-style top-center HUD."""
from __future__ import annotations

import ctypes as C
import sys
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import ttk

TRANSPARENT_KEY = "#010203"
ACCENT_BLUE = "#38bdf8"
ACCENT_CYAN = "#60ebdd"
ACCENT_AMBER = "#fbbf24"
HUD_BG = "#10213b"
HUD_BORDER = "#2c4c7e"


@dataclass
class OverlayMark:
    kind: str  # highlight | arrow | annotate | click_preview
    coords: tuple[int, ...]
    text: str = ""
    color: str = ACCENT_CYAN


@dataclass
class OverlayState:
    """Pure, display-independent overlay state for tests and Tk rendering."""

    marks: list[OverlayMark] = field(default_factory=list)
    max_marks: int = 24

    def apply(self, event: dict) -> None:
        op = event.get("op")
        if op == "clear":
            self.marks.clear()
            return
        if op == "clear_preview":
            self.marks = [m for m in self.marks if m.kind != "click_preview"]
            return
        if op == "click_preview":
            self.marks = [m for m in self.marks if m.kind != "click_preview"]
            self.marks.append(
                OverlayMark("click_preview", (int(event["x"]), int(event["y"])), event.get("text", ""), ACCENT_AMBER)
            )
        elif op == "highlight":
            self.marks.append(
                OverlayMark(
                    "highlight",
                    (int(event["x"]), int(event["y"]), int(event["w"]), int(event["h"])),
                    event.get("text", ""),
                    ACCENT_CYAN,
                )
            )
        elif op == "arrow":
            self.marks.append(
                OverlayMark(
                    "arrow",
                    (int(event["x1"]), int(event["y1"]), int(event["x2"]), int(event["y2"])),
                    event.get("text", ""),
                    ACCENT_BLUE,
                )
            )
        elif op == "annotate":
            self.marks.append(
                OverlayMark("annotate", (int(event["x"]), int(event["y"])), event.get("text", ""), ACCENT_CYAN)
            )
        if len(self.marks) > self.max_marks:
            self.marks = self.marks[-self.max_marks :]


def _make_click_through(window: tk.Toplevel) -> None:
    """Allow mouse clicks to pass straight through the overlay on Windows."""
    if sys.platform != "win32":
        return
    try:
        user32 = C.WinDLL("user32")
        hwnd = window.winfo_id()
        hwnd = user32.GetAncestor(hwnd, 2) or hwnd
        # GWL_EXSTYLE = -20; WS_EX_LAYERED = 0x80000; WS_EX_TRANSPARENT = 0x20; WS_EX_NOACTIVATE = 0x08000000
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x08000000)
    except Exception:
        pass


class ScreenOverlay:
    """Click-through transparent canvas drawing highlights, arrows, and notes over the desktop."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.state = OverlayState()
        self.win: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self._origin = (0, 0)

    def _ensure_window(self, origin_x: int = 0, origin_y: int = 0, width: int | None = None, height: int | None = None):
        w = width or self.root.winfo_screenwidth()
        h = height or self.root.winfo_screenheight()
        self._origin = (origin_x, origin_y)
        if self.win is None or not self.win.winfo_exists():
            win = self.win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            if sys.platform == "win32":
                win.attributes("-transparentcolor", TRANSPARENT_KEY)
            else:
                win.attributes("-alpha", 0.35)
            win.configure(bg=TRANSPARENT_KEY)
            self.canvas = tk.Canvas(win, bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
            self.canvas.pack(fill="both", expand=True)
            win.geometry(f"{w}x{h}+{origin_x}+{origin_y}")
            win.update_idletasks()
            _make_click_through(win)
        else:
            self.win.geometry(f"{w}x{h}+{origin_x}+{origin_y}")
            self.win.deiconify()

    def apply(self, event: dict) -> None:
        self.state.apply(event)
        if not self.state.marks:
            self.clear()
            return
        ox = int(event.get("origin_x", self._origin[0]))
        oy = int(event.get("origin_y", self._origin[1]))
        dw = event.get("display_w")
        dh = event.get("display_h")
        self._ensure_window(ox, oy, dw, dh)
        self._render()

    def clear(self) -> None:
        self.state.marks.clear()
        if self.win is not None and self.win.winfo_exists():
            if self.canvas is not None:
                self.canvas.delete("all")
            self.win.withdraw()

    def destroy(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()
        self.win = None
        self.canvas = None

    def _render(self) -> None:
        if self.canvas is None:
            return
        c = self.canvas
        c.delete("all")
        ox, oy = self._origin
        for mark in self.state.marks:
            if mark.kind == "highlight":
                x, y, w, h = mark.coords
                x0, y0 = x - ox, y - oy
                x1, y1 = x0 + w, y0 + h
                c.create_rectangle(x0, y0, x1, y1, outline=mark.color, width=3)
                if mark.text:
                    self._draw_pill(c, x0, max(4, y0 - 26), mark.text, mark.color)
            elif mark.kind == "arrow":
                x1, y1, x2, y2 = mark.coords
                ax1, ay1, ax2, ay2 = x1 - ox, y1 - oy, x2 - ox, y2 - oy
                c.create_line(ax1, ay1, ax2, ay2, fill=mark.color, width=4, arrow=tk.LAST, arrowshape=(14, 18, 6))
                if mark.text:
                    self._draw_pill(c, ax1, max(4, ay1 - 24), mark.text, mark.color)
            elif mark.kind == "annotate":
                x, y = mark.coords
                self._draw_pill(c, x - ox, y - oy, mark.text, mark.color)
            elif mark.kind == "click_preview":
                x, y = mark.coords
                cx, cy = x - ox, y - oy
                c.create_oval(cx - 14, cy - 14, cx + 14, cy + 14, outline=mark.color, width=3)
                c.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=mark.color, outline=mark.color)
                if mark.text:
                    self._draw_pill(c, cx + 18, cy - 10, mark.text, mark.color)

    @staticmethod
    def _draw_pill(c: tk.Canvas, x: int, y: int, text: str, border: str) -> None:
        tid = c.create_text(x + 8, y + 4, text=text[:120], anchor="nw", fill="white", font=("Segoe UI", 10, "bold"))
        bbox = c.bbox(tid)
        if bbox:
            bg = c.create_rectangle(bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3, fill=HUD_BG, outline=border, width=2)
            c.tag_lower(bg, tid)


class SkydiveHUD:
    """Top-center floating Skydive-style command, live-steering, and tutor pill."""

    def __init__(self, desk):
        self.desk = desk
        self.win: tk.Toplevel | None = None
        self.entry: ttk.Entry | None = None
        self.steer_var = tk.StringVar(master=desk.root) if getattr(desk, "root", None) is not None else None
        self._drag_offset = (0, 0)
        self._lang = "en"
        self.go_btn: ttk.Button | None = None
        self.mic_btn: ttk.Button | None = None
        self.guide_chk: ttk.Checkbutton | None = None
        self.speed_lbl: ttk.Label | None = None
        self.clear_btn: ttk.Button | None = None
        self.stop_btn: ttk.Button | None = None

    def is_open(self) -> bool:
        return self.win is not None and self.win.winfo_exists()

    def toggle(self) -> None:
        if self.is_open():
            self.close()
        else:
            self.open()

    def apply_language(self, lang: str) -> None:
        from .i18n import tr

        self._lang = lang
        if not self.is_open():
            return
        if self.go_btn is not None:
            self.go_btn.configure(text=tr(lang, "btn.go_steer"))
        if self.mic_btn is not None:
            self.mic_btn.configure(text=tr(lang, "btn.mic"))
        if self.guide_chk is not None:
            self.guide_chk.configure(text=tr(lang, "chk.guide"))
        if self.speed_lbl is not None:
            self.speed_lbl.configure(text=tr(lang, "lbl.speed"))
        if self.clear_btn is not None:
            self.clear_btn.configure(text=tr(lang, "btn.clear_marks"))
        if self.stop_btn is not None:
            self.stop_btn.configure(text=tr(lang, "btn.stop"))

    def open(self) -> None:
        if self.is_open():
            self.win.deiconify()
            self.win.lift()
            return
        if self.steer_var is None:
            self.steer_var = tk.StringVar(master=self.desk.root)
        win = self.win = tk.Toplevel(self.desk.root)
        win.title("Voice-control-agent HUD")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=HUD_BORDER, padx=2, pady=2)

        shell = tk.Frame(win, bg=HUD_BG, padx=12, pady=8)
        shell.pack(fill="both", expand=True)

        top = tk.Frame(shell, bg=HUD_BG)
        top.pack(fill="x")
        top.bind("<ButtonPress-1>", lambda e: self._start_drag(e))
        top.bind("<B1-Motion>", lambda e: self._on_drag(e))
        tk.Label(top, text="●", fg=ACCENT_CYAN, bg=HUD_BG, font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(top, textvariable=self.desk.status, fg="white", bg=HUD_BG, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=(4, 10)
        )
        tk.Label(top, textvariable=self.desk.route_text, fg="#9ec5ff", bg=HUD_BG, font=("Segoe UI", 8)).pack(
            side="left"
        )
        tk.Button(
            top, text="✕", command=self.close, bg=HUD_BG, fg="#9ec5ff", relief="flat", bd=0, cursor="hand2"
        ).pack(side="right")

        mid = tk.Frame(shell, bg=HUD_BG)
        mid.pack(fill="x", pady=(6, 4))
        self.entry = ttk.Entry(mid, textvariable=self.steer_var, width=44)
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.entry.bind("<Return>", lambda _: self._submit())
        self.go_btn = ttk.Button(mid, text="Go / Steer", style="Primary.TButton", command=self._submit)
        self.go_btn.pack(side="left", padx=(0, 4))
        self.mic_btn = ttk.Button(mid, text="Mic", command=lambda: self.desk.start("dictate"))
        self.mic_btn.pack(side="left")

        bot = tk.Frame(shell, bg=HUD_BG)
        bot.pack(fill="x")
        self.guide_chk = ttk.Checkbutton(
            bot, text="Guide only (Tutor)", variable=self.desk.guide_only, command=self.desk.update_mode
        )
        self.guide_chk.pack(side="left")
        self.speed_lbl = ttk.Label(bot, text="Speed:", style="Note.TLabel")
        self.speed_lbl.pack(side="left", padx=(8, 4))
        speed_box = ttk.Combobox(
            bot,
            textvariable=self.desk.action_speed,
            values=("Deliberate", "Balanced", "Fast"),
            width=10,
            state="readonly",
        )
        speed_box.pack(side="left")
        self.clear_btn = ttk.Button(bot, text="Clear marks", command=self.desk.clear_overlay)
        self.clear_btn.pack(side="right", padx=(4, 0))
        self.stop_btn = ttk.Button(bot, text="Stop", style="Alert.TButton", command=self.desk.cancel_task)
        self.stop_btn.pack(side="right")

        win.bind("<Escape>", lambda _: self.close())
        self.apply_language(self._lang)
        win.update_idletasks()
        sw = win.winfo_screenwidth()
        w = max(560, win.winfo_reqwidth())
        x = max(12, (sw - w) // 2)
        win.geometry(f"{w}x{win.winfo_reqheight()}+{x}+12")
        if self.entry is not None:
            self.entry.focus_set()

    def _start_drag(self, event) -> None:
        if self.win is not None:
            self._drag_offset = (event.x_root - self.win.winfo_x(), event.y_root - self.win.winfo_y())

    def _on_drag(self, event) -> None:
        if self.win is not None:
            x = event.x_root - self._drag_offset[0]
            y = event.y_root - self._drag_offset[1]
            self.win.geometry(f"+{x}+{y}")

    def _submit(self) -> None:
        text = self.steer_var.get().strip()
        if not text:
            return
        self.steer_var.set("")
        self.desk.submit_hud(text)

    def close(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()
        self.win = None
        self.entry = None
        self.go_btn = self.mic_btn = self.guide_chk = self.speed_lbl = self.clear_btn = self.stop_btn = None
