"""Liquid Glass transparent overlay: animated multi-agent cursors, click ripples, background orb, and Skydive HUD."""
from __future__ import annotations

import ctypes as C
import math
import sys
import time
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import ttk

TRANSPARENT_KEY = "#010203"
ACCENT_BLUE = "#38bdf8"
ACCENT_CYAN = "#60ebdd"
ACCENT_VIOLET = "#a78bfa"
ACCENT_AMBER = "#fbbf24"
ACCENT_MINT = "#34d399"
HUD_BG = "#0d192b"
HUD_SURFACE = "#132238"
HUD_BORDER = "#2d4c78"
HUD_INK = "#eef5ff"
HUD_MUTED = "#94acc9"

AGENT_PALETTE = {
    "1": ("Planner", ACCENT_CYAN),
    "2": ("Browser", ACCENT_BLUE),
    "3": ("Verifier", ACCENT_VIOLET),
}


@dataclass
class OverlayMark:
    kind: str  # highlight | arrow | annotate | click_preview
    coords: tuple[int, ...]
    text: str = ""
    color: str = ACCENT_CYAN


@dataclass
class AgentCursor:
    agent_id: str
    label: str
    color: str
    x: float
    y: float
    target_x: float
    target_y: float
    ripple: float = 0.0
    updated_at: float = 0.0


@dataclass
class BackgroundStatus:
    visible: bool = False
    mode: str = ""  # voice | agent | swarm | tutor | browser
    label: str = ""
    detail: str = ""
    pulse: float = 0.0


@dataclass
class PointerSpotlight:
    visible: bool = False
    x: float = 0.0
    y: float = 0.0
    target_x: float = 0.0
    target_y: float = 0.0
    ripple: float = 0.0
    pressed: bool = False
    initialized: bool = False


@dataclass
class OverlayState:
    """Pure, display-independent overlay state for tests and smooth 30fps Tk rendering."""

    marks: list[OverlayMark] = field(default_factory=list)
    cursors: dict[str, AgentCursor] = field(default_factory=dict)
    status: BackgroundStatus = field(default_factory=BackgroundStatus)
    spotlight: PointerSpotlight = field(default_factory=PointerSpotlight)
    max_marks: int = 24

    def apply(self, event: dict, *, now: float | None = None) -> None:
        op = event.get("op")
        ts = time.monotonic() if now is None else now
        if op == "clear":
            self.marks.clear()
            self.cursors.clear()
            return
        if op == "clear_marks":
            self.marks.clear()
            return
        if op == "clear_preview":
            self.marks = [m for m in self.marks if m.kind != "click_preview"]
            return
        if op == "clear_cursors":
            self.cursors.clear()
            return
        if op == "pointer":
            visible = bool(event.get("visible", True))
            self.spotlight.visible = visible
            if not visible:
                self.spotlight.ripple = 0.0
                self.spotlight.pressed = False
                return
            tx = float(event.get("x", self.spotlight.target_x))
            ty = float(event.get("y", self.spotlight.target_y))
            if not self.spotlight.initialized:
                self.spotlight.x = tx
                self.spotlight.y = ty
                self.spotlight.initialized = True
            self.spotlight.target_x = tx
            self.spotlight.target_y = ty
            if "pressed" in event:
                self.spotlight.pressed = bool(event["pressed"])
            if event.get("click"):
                self.spotlight.ripple = 1.0
            return
        if op == "bg_status":
            self.status.visible = bool(event.get("visible", False))
            self.status.mode = str(event.get("mode", ""))[:24]
            self.status.label = str(event.get("label", ""))[:48]
            self.status.detail = str(event.get("detail", ""))[:48]
            return
        if op == "cursor":
            aid = str(event.get("agent_id", "1"))
            default_label, default_color = AGENT_PALETTE.get(aid, (f"Agent {aid}", ACCENT_CYAN))
            label = str(event.get("label") or default_label)[:28]
            color = str(event.get("color") or default_color)
            tx, ty = float(event["x"]), float(event["y"])
            ripple = 1.0 if event.get("click") else 0.0
            existing = self.cursors.get(aid)
            if existing is None:
                self.cursors[aid] = AgentCursor(
                    agent_id=aid,
                    label=label,
                    color=color,
                    x=tx,
                    y=ty,
                    target_x=tx,
                    target_y=ty,
                    ripple=ripple,
                    updated_at=ts,
                )
            else:
                existing.label = label
                existing.color = color
                existing.target_x = tx
                existing.target_y = ty
                if ripple > 0:
                    existing.ripple = ripple
                existing.updated_at = ts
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

    def step(self, dt_s: float) -> bool:
        """Advance cursor interpolation, click ripples, spotlight, and orb pulse. Return True while animating."""
        dt = max(0.001, min(0.25, float(dt_s)))
        alpha = min(1.0, dt * 15.0)
        animating = False
        for cur in self.cursors.values():
            dx = cur.target_x - cur.x
            dy = cur.target_y - cur.y
            if abs(dx) > 0.6 or abs(dy) > 0.6:
                cur.x += dx * alpha
                cur.y += dy * alpha
                animating = True
            else:
                cur.x = cur.target_x
                cur.y = cur.target_y
            if cur.ripple > 0.0:
                cur.ripple = max(0.0, cur.ripple - dt * 2.2)
                animating = True
        sp = self.spotlight
        if sp.visible:
            sdx = sp.target_x - sp.x
            sdy = sp.target_y - sp.y
            s_alpha = min(1.0, dt * 24.0)
            if abs(sdx) > 0.5 or abs(sdy) > 0.5:
                sp.x += sdx * s_alpha
                sp.y += sdy * s_alpha
                animating = True
            else:
                sp.x = sp.target_x
                sp.y = sp.target_y
            if sp.ripple > 0.0:
                sp.ripple = max(0.0, sp.ripple - dt * 2.6)
                animating = True
        if self.status.visible:
            self.status.pulse = (self.status.pulse + dt * 3.4) % (math.pi * 2)
            animating = True
        return animating

    def has_visuals(self) -> bool:
        return bool(self.marks or self.cursors or self.status.visible or self.spotlight.visible)


def _make_click_through(window: tk.Toplevel) -> None:
    """Allow mouse clicks to pass straight through the overlay on Windows."""
    if sys.platform != "win32":
        return
    try:
        user32 = C.WinDLL("user32")
        hwnd = window.winfo_id()
        hwnd = user32.GetAncestor(hwnd, 2) or hwnd
        # GWL_EXSTYLE = -20; WS_EX_LAYERED = 0x80000; WS_EX_TRANSPARENT = 0x20; WS_EX_NOACTIVATE = 0x08000000; WS_EX_TOOLWINDOW = 0x80
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x08000000 | 0x80)
    except Exception:
        pass


def build_swarm_keyframes(ox: int, oy: int, w: int, h: int) -> list[list[dict]]:
    """Return coordinated 3-cursor keyframes (Planner, Browser, Verifier) for a smooth swarm animation."""
    return [
        [
            {"op": "bg_status", "visible": True, "mode": "swarm", "label": "3 Agents · Swarm active", "detail": "Coordinated desktop demo"},
            {"op": "cursor", "agent_id": "1", "x": ox + w * 0.22, "y": oy + h * 0.28, "label": "Agent 1 · Planner", "click": False},
            {"op": "cursor", "agent_id": "2", "x": ox + w * 0.72, "y": oy + h * 0.26, "label": "Agent 2 · Browser", "click": False},
            {"op": "cursor", "agent_id": "3", "x": ox + w * 0.50, "y": oy + h * 0.72, "label": "Agent 3 · Verifier", "click": False},
        ],
        [
            {"op": "cursor", "agent_id": "1", "x": ox + w * 0.34, "y": oy + h * 0.42, "label": "Agent 1 · Planner", "click": True},
            {"op": "cursor", "agent_id": "2", "x": ox + w * 0.64, "y": oy + h * 0.48, "label": "Agent 2 · Browser", "click": True},
            {"op": "cursor", "agent_id": "3", "x": ox + w * 0.48, "y": oy + h * 0.54, "label": "Agent 3 · Verifier", "click": False},
        ],
        [
            {"op": "cursor", "agent_id": "1", "x": ox + w * 0.26, "y": oy + h * 0.62, "label": "Agent 1 · Planner", "click": False},
            {"op": "cursor", "agent_id": "2", "x": ox + w * 0.76, "y": oy + h * 0.36, "label": "Agent 2 · Browser", "click": True},
            {"op": "cursor", "agent_id": "3", "x": ox + w * 0.56, "y": oy + h * 0.66, "label": "Agent 3 · Verifier", "click": True},
        ],
        [
            {"op": "cursor", "agent_id": "1", "x": ox + w * 0.45, "y": oy + h * 0.32, "label": "Agent 1 · Planner", "click": True},
            {"op": "cursor", "agent_id": "2", "x": ox + w * 0.58, "y": oy + h * 0.30, "label": "Agent 2 · Browser", "click": False},
            {"op": "cursor", "agent_id": "3", "x": ox + w * 0.50, "y": oy + h * 0.45, "label": "Agent 3 · Verifier", "click": True},
        ],
    ]


class ScreenOverlay:
    """Click-through transparent canvas drawing marks, animated multi-agent cursors, and background orb."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.state = OverlayState()
        self.win: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self._origin = (0, 0)
        self._size = (0, 0)
        self._anim_after: str | None = None
        self._swarm_afters: list[str] = []
        self._last_tick = time.monotonic()
        self._destroyed = False

    def _ensure_window(self, origin_x: int = 0, origin_y: int = 0, width: int | None = None, height: int | None = None):
        w = width or max(800, self.root.winfo_screenwidth())
        h = height or max(600, self.root.winfo_screenheight())
        geom = f"{w}x{h}+{origin_x}+{origin_y}"
        if self.win is None or not self.win.winfo_exists():
            self._origin = (origin_x, origin_y)
            self._size = (w, h)
            win = self.win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            if sys.platform == "win32":
                win.attributes("-transparentcolor", TRANSPARENT_KEY)
            else:
                win.attributes("-alpha", 0.55)
            win.configure(bg=TRANSPARENT_KEY)
            self.canvas = tk.Canvas(win, bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
            self.canvas.pack(fill="both", expand=True)
            win.geometry(geom)
            win.update_idletasks()
            _make_click_through(win)
        else:
            if (origin_x, origin_y) != self._origin or (w, h) != self._size:
                self._origin = (origin_x, origin_y)
                self._size = (w, h)
                self.win.geometry(geom)
            if str(self.win.state()) == "withdrawn":
                self.win.deiconify()

    def apply(self, event: dict) -> None:
        if self._destroyed:
            return
        self.state.apply(event)
        if not self.state.has_visuals():
            self.hide()
            return
        ox = int(event.get("origin_x", self._origin[0]))
        oy = int(event.get("origin_y", self._origin[1]))
        dw = event.get("display_w") or (self._size[0] or None)
        dh = event.get("display_h") or (self._size[1] or None)
        self._ensure_window(ox, oy, dw, dh)
        self._render()
        self._ensure_ticking()

    def start_swarm_demo(self) -> None:
        """Animate 3 distinct agent cursors gliding and clicking across the screen."""
        self.cancel_swarm_demo()
        w = max(800, self.root.winfo_screenwidth())
        h = max(600, self.root.winfo_screenheight())
        frames = build_swarm_keyframes(0, 0, w, h)
        for idx, batch in enumerate(frames):
            delay_ms = idx * 850
            tid = self.root.after(delay_ms, lambda items=batch: [self.apply(ev) for ev in items])
            self._swarm_afters.append(tid)
        end_tid = self.root.after(
            len(frames) * 850 + 700,
            lambda: [
                self.apply({"op": "clear_cursors"}),
                self.apply({"op": "bg_status", "visible": False}),
            ],
        )
        self._swarm_afters.append(end_tid)

    def cancel_swarm_demo(self) -> None:
        for tid in self._swarm_afters:
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self._swarm_afters.clear()

    def _ensure_ticking(self) -> None:
        if self._destroyed or self._anim_after is not None:
            return
        self._last_tick = time.monotonic()
        self._anim_after = self.root.after(32, self._tick)

    def _tick(self) -> None:
        self._anim_after = None
        if self._destroyed or self.win is None or not self.win.winfo_exists():
            return
        now = time.monotonic()
        dt = now - self._last_tick
        self._last_tick = now
        keep_going = self.state.step(dt)
        if not self.state.has_visuals():
            self.hide()
            return
        self._render()
        if keep_going and not self._destroyed:
            self._anim_after = self.root.after(32, self._tick)

    def hide(self) -> None:
        if self._anim_after is not None:
            try:
                self.root.after_cancel(self._anim_after)
            except Exception:
                pass
            self._anim_after = None
        if self.win is not None and self.win.winfo_exists():
            if self.canvas is not None:
                self.canvas.delete("all")
            self.win.withdraw()

    def clear(self) -> None:
        self.cancel_swarm_demo()
        self.state.marks.clear()
        self.state.cursors.clear()
        if not self.state.has_visuals():
            self.hide()
        else:
            self._render()

    def destroy(self) -> None:
        self._destroyed = True
        self.cancel_swarm_demo()
        if self._anim_after is not None:
            try:
                self.root.after_cancel(self._anim_after)
            except Exception:
                pass
            self._anim_after = None
        if self.win is not None:
            try:
                if self.win.winfo_exists():
                    self.win.destroy()
            except tk.TclError:
                pass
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
                c.create_oval(cx - 15, cy - 15, cx + 15, cy + 15, outline=mark.color, width=3)
                c.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=mark.color, outline=mark.color)
                if mark.text:
                    self._draw_pill(c, cx + 18, cy - 10, mark.text, mark.color)

        if self.state.spotlight.visible:
            self._draw_pointer_spotlight(c, self.state.spotlight, ox, oy)

        for cur in self.state.cursors.values():
            self._draw_cursor(c, cur, ox, oy)

        if self.state.status.visible:
            self._draw_background_badge(c, self.state.status)

    def _draw_pointer_spotlight(self, c: tk.Canvas, sp: PointerSpotlight, ox: int, oy: int) -> None:
        px, py = sp.x - ox, sp.y - oy
        color = ACCENT_AMBER if sp.pressed else ACCENT_CYAN
        r_outer = 18 if not sp.pressed else 14
        c.create_oval(px - r_outer, py - r_outer, px + r_outer, py + r_outer, outline=color, width=2)
        c.create_oval(px - 22, py - 22, px + 22, py + 22, outline=ACCENT_BLUE, width=1)
        # Non-obstructing cardinal ticks leaving the exact cursor tip open.
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            c.create_line(px + dx * 10, py + dy * 10, px + dx * 16, py + dy * 16, fill=color, width=2)
        if sp.ripple > 0.0:
            prog = 1.0 - sp.ripple
            r1 = 12 + prog * 34
            r2 = 7 + prog * 22
            c.create_oval(px - r1, py - r1, px + r1, py + r1, outline=ACCENT_AMBER, width=2)
            c.create_oval(px - r2, py - r2, px + r2, py + r2, outline="#ffffff", width=2)
        self._draw_pill(c, int(px + 20), int(py + 18), f"{int(sp.x)}, {int(sp.y)}", color, font_size=8)

    def _draw_cursor(self, c: tk.Canvas, cur: AgentCursor, ox: int, oy: int) -> None:
        cx, cy = cur.x - ox, cur.y - oy
        if cur.ripple > 0.0:
            prog = 1.0 - cur.ripple
            r1 = 7 + prog * 28
            r2 = 4 + prog * 17
            c.create_oval(cx - r1, cy - r1, cx + r1, cy + r1, outline=cur.color, width=2)
            c.create_oval(cx - r2, cy - r2, cx + r2, cy + r2, outline="#ffffff", width=2)
        c.create_polygon(
            cx, cy,
            cx + 20, cy + 9,
            cx + 10, cy + 12,
            cx + 6, cy + 22,
            fill=cur.color,
            outline=HUD_BG,
            width=2,
        )
        if cur.label:
            self._draw_pill(c, int(cx + 16), int(cy + 16), cur.label, cur.color, font_size=9)

    def _draw_background_badge(self, c: tk.Canvas, st: BackgroundStatus) -> None:
        w = self._size[0] or 1000
        mode_color = {
            "voice": ACCENT_MINT,
            "swarm": ACCENT_VIOLET,
            "tutor": ACCENT_AMBER,
            "browser": ACCENT_BLUE,
        }.get(st.mode, ACCENT_CYAN)
        text = st.label or "Agent active"
        if st.detail:
            text = f"{text} · {st.detail}"
        pad_right = 24
        y = 18
        approx_w = min(360, max(150, len(text) * 7 + 44))
        x = max(16, w - approx_w - pad_right)
        bg = c.create_rectangle(x, y, x + approx_w, y + 32, fill=HUD_BG, outline=mode_color, width=2)
        pulse_r = 4.5 + 1.8 * (0.5 + 0.5 * math.sin(st.pulse))
        c.create_oval(x + 16 - pulse_r - 2, y + 16 - pulse_r - 2, x + 16 + pulse_r + 2, y + 16 + pulse_r + 2, outline=mode_color, width=1)
        c.create_oval(x + 16 - 4, y + 16 - 4, x + 16 + 4, y + 16 + 4, fill=mode_color, outline=mode_color)
        tid = c.create_text(x + 30, y + 16, text=text[:46], anchor="w", fill=HUD_INK, font=("Segoe UI", 9, "bold"))
        c.tag_raise(tid, bg)

    @staticmethod
    def _draw_pill(c: tk.Canvas, x: int, y: int, text: str, border: str, *, font_size: int = 10) -> None:
        tid = c.create_text(x + 8, y + 4, text=text[:120], anchor="nw", fill=HUD_INK, font=("Segoe UI", font_size, "bold"))
        bbox = c.bbox(tid)
        if bbox:
            bg = c.create_rectangle(bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3, fill=HUD_BG, outline=border, width=2)
            c.tag_lower(bg, tid)


class SkydiveHUD:
    """Top-center floating Liquid Glass command, live-steering, swarm demo, and tutor pill."""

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
        self.swarm_btn: ttk.Button | None = None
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
        if self.swarm_btn is not None:
            self.swarm_btn.configure(text=tr(lang, "btn.swarm_demo"))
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
        if sys.platform == "win32":
            try:
                win.attributes("-alpha", 0.94)
            except Exception:
                pass
        win.configure(bg=HUD_BORDER, padx=1, pady=1)

        shell = tk.Frame(win, bg=HUD_BG, padx=14, pady=10)
        shell.pack(fill="both", expand=True)

        top = tk.Frame(shell, bg=HUD_BG)
        top.pack(fill="x")
        top.bind("<ButtonPress-1>", self._start_drag)
        top.bind("<B1-Motion>", self._on_drag)
        tk.Label(top, text="●", fg=ACCENT_CYAN, bg=HUD_BG, font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(top, textvariable=self.desk.status, fg=HUD_INK, bg=HUD_BG, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=(5, 10)
        )
        tk.Label(top, textvariable=self.desk.route_text, fg=HUD_MUTED, bg=HUD_BG, font=("Segoe UI", 8)).pack(
            side="left"
        )
        tk.Button(
            top, text="✕", command=self.close, bg=HUD_BG, fg=HUD_MUTED, relief="flat", bd=0, cursor="hand2"
        ).pack(side="right")

        mid = tk.Frame(shell, bg=HUD_BG)
        mid.pack(fill="x", pady=(8, 6))
        self.entry = ttk.Entry(mid, textvariable=self.steer_var, width=42)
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
        self.swarm_btn = ttk.Button(bot, text="3-Agent Swarm", command=self.desk.play_swarm_demo)
        self.swarm_btn.pack(side="left", padx=(6, 0))
        if hasattr(self.desk, "cursor_spotlight"):
            ttk.Checkbutton(
                bot,
                text="Cursor",
                variable=self.desk.cursor_spotlight,
                command=self.desk.apply_pointer_spotlight,
            ).pack(side="left", padx=(6, 0))
        self.clear_btn = ttk.Button(bot, text="Clear marks", command=self.desk.clear_overlay)
        self.clear_btn.pack(side="right", padx=(4, 0))
        self.stop_btn = ttk.Button(bot, text="Stop", style="Alert.TButton", command=self.desk.cancel_task)
        self.stop_btn.pack(side="right")

        win.bind("<Escape>", lambda _: self.close())
        self.apply_language(self._lang)
        win.update_idletasks()
        sw = win.winfo_screenwidth()
        w = max(620, win.winfo_reqwidth())
        x = max(12, (sw - w) // 2)
        win.geometry(f"{w}x{win.winfo_reqheight()}+{x}+14")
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
        self.go_btn = self.mic_btn = self.guide_chk = self.speed_lbl = self.swarm_btn = self.clear_btn = self.stop_btn = None
