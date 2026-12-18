"""Windows desk. All Tk access stays on this thread, including permission prompts."""
from __future__ import annotations

import ctypes as C
import math
import os
import sys
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from PIL import Image, ImageTk

from .app_profiles import family_for
from .audio.conversation import MODELS as REALTIME_MODELS, VOICES
from .audio.gpt_live import MODEL as GPT_LIVE, VOICES as LIVE_VOICES
from .browser_cdp import BrowserError, find_browser_executable, launch_debug_browser
from .call_controls import CHAT, CallControls
from .capture import displays as capture_displays
from .cli import KEY_ENV_FOR, _vendor_has_key
from .config import split_spec
from .connections import DECIDERS, DesktopConfig
from .custom_profiles import custom_shortcut_for
from .desktop_jobs import Job, Output
from .hotkeys import GlobalHotkeys
from .i18n import LANGUAGE_NAMES, LANGUAGES, tr
from .keystore import clear_all_secrets, is_supported as keystore_supported, load_secret, save_secret
from .os_tools import resolve_app
from .overlay import ScreenOverlay, SkydiveHUD
from .preferences import Preferences, clear_history, load_preferences, recent_tasks, remember_task, save_preferences
from .providers.claude_cli import CLAUDE_CLI_MODELS
from .quick_actions import ACTIONS, QuickAction, exact_action, window_action
from .routing import (
    OPENROUTER_COMPUTER_USE_MODELS,
    OPENROUTER_MODEL_NOTES,
    PRESETS,
    PROFILES,
    PROVIDERS,
    apply_profile,
    pick_live_openrouter_model,
    prioritize_openrouter_models,
    profiles_for,
    select_model,
)
from .safety import KillSwitch
from .signal_view import Signal
from .ui_dialogs import open_history_dialog, open_workflows_dialog
from .usage import SessionUsage
from .workspace_ui import Workspace

INK, BLUE, MUTED, BG, LINE = "#f1f6ff", "#38bdf8", "#8fa7c9", "#080f1d", "#243d63"
SURFACE, ELEVATED = "#0f1b30", "#182b49"
DARK, CYAN, RED, VIOLET = "#050912", "#2dd4bf", "#e11d48", "#818cf8"
DEMO = "Move the pointer, click and type a greeting in a simulation."
TABS = ("Start", "Talk", "Task", "Shortcuts", "Models", "Controls")
MODES = {"GPT-Live": "gpt_live", "OpenAI Realtime": "realtime", "Selected model": "turn"}


def label(parent, text="", *, mini=False, **kw):
    return ttk.Label(parent, text=text, style="Note.TLabel" if mini else "TLabel", **kw)


def combo(parent, variable, values, size=18):
    return ttk.Combobox(parent, values=list(values), width=size, state="readonly", textvariable=variable)


def button(parent, text, command, style=""):
    return ttk.Button(parent, text=text, command=command, style=style + "TButton")


def field(parent, title, variable, values=None, width=16, secret=False):
    box = ttk.Frame(parent)
    box.pack(side="left", expand=True, fill="x", padx=(0, 8))
    label(box, title, mini=True).pack(anchor="w", pady=(0, 4))
    widget = (combo(box, variable, values, width) if values is not None
              else ttk.Entry(box, textvariable=variable, width=width, show="•" if secret else ""))
    widget.pack(fill="x")
    return widget


def row(parent, pad=6):
    frame = ttk.Frame(parent)
    frame.pack(fill="x", pady=pad)
    return frame


def _apply_windows_glass(root: tk.Tk) -> None:
    """Enable dark titlebar and rounded Liquid Glass corners on Windows 11 when available."""
    if sys.platform != "win32":
        return
    try:
        root.update_idletasks()
        dwm = C.WinDLL("dwmapi")
        user32 = C.WinDLL("user32")
        hwnd = user32.GetAncestor(root.winfo_id(), 2) or root.winfo_id()
        for attr, val in ((20, 1), (33, 2)):  # DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_WINDOW_CORNER_PREFERENCE=Round
            dwm.DwmSetWindowAttribute(hwnd, attr, C.byref(C.c_int(val)), 4)
    except Exception:
        pass


def style_window(root):
    root.configure(background=BG)
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", ELEVATED)
    root.option_add("*TCombobox*Listbox.selectForeground", CYAN)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 10), foreground=INK, background=BG, bordercolor=LINE,
                    troughcolor=DARK, selectbackground=ELEVATED, selectforeground=CYAN)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=SURFACE, bordercolor=LINE, relief="solid", borderwidth=1)
    style.configure("TLabel", font=("Segoe UI", 10), foreground=INK, background=BG)
    style.configure("Note.TLabel", font=("Segoe UI", 9), foreground=MUTED, background=BG)
    style.configure("TEntry", fieldbackground=SURFACE, foreground=INK, insertcolor=CYAN,
                    selectbackground="#23416e", selectforeground="#ffffff",
                    bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, padding=7)
    style.map("TEntry", bordercolor=[("focus", BLUE), ("!focus", LINE)],
              fieldbackground=[("disabled", DARK)])
    style.configure("TCombobox", fieldbackground=SURFACE, background=ELEVATED, foreground=INK,
                    arrowcolor=CYAN, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                    selectbackground=SURFACE, selectforeground=INK, padding=6)
    style.map("TCombobox", fieldbackground=[("readonly", SURFACE), ("disabled", DARK)],
              foreground=[("disabled", MUTED)], bordercolor=[("focus", BLUE)])
    style.configure("TButton", background=ELEVATED, foreground=INK, padding=(13, 8),
                    relief="flat", borderwidth=1, bordercolor="#294670",
                    lightcolor=ELEVATED, darkcolor=ELEVATED, focuscolor=BLUE, focusthickness=0, width=-8)
    style.map("TButton", background=[("active", "#223b63"), ("disabled", "#0d1729")],
              foreground=[("disabled", "#566a85")], bordercolor=[("active", BLUE)])
    for name, bg, active, fg, border in (
        ("Primary.", "#2563eb", "#3b82f6", "#ffffff", "#3b82f6"),
        ("Accent.", "#0d9488", "#14b8a6", "#ffffff", "#2dd4bf"),
        ("Alert.", RED, "#f43f5e", "#ffffff", "#fb7185"),
        ("Tile.", "#111f38", "#1c3359", INK, LINE),
    ):
        style.configure(name + "TButton", background=bg, foreground=fg, bordercolor=border,
                        lightcolor=bg, darkcolor=bg, relief="flat", borderwidth=1,
                        font=("Segoe UI", 10, "bold"))
        style.map(name + "TButton", background=[("disabled", "#132036"), ("active", active)],
                  foreground=[("disabled", "#566a85")], bordercolor=[("active", fg)])
    style.configure("TMenubutton", background=ELEVATED, foreground=INK, padding=(11, 7),
                    bordercolor=LINE, lightcolor=ELEVATED, darkcolor=ELEVATED, arrowcolor=CYAN)
    style.map("TMenubutton", background=[("active", "#223b63")])
    style.configure("TCheckbutton", background=BG, foreground=INK, padding=5,
                    indicatorbackground=SURFACE, indicatorforeground=CYAN, indicatorrelief="flat")
    style.map("TCheckbutton", background=[("active", "#0c172b")],
              indicatorbackground=[("selected", CYAN), ("!selected", SURFACE)],
              indicatorcolor=[("selected", CYAN), ("!selected", SURFACE)])
    style.configure("Heading.TLabel", font=("Segoe UI", 15, "bold"), foreground=INK, background=BG)
    style.configure("Card.TLabel", background=SURFACE, padding=12, foreground=INK,
                    borderwidth=1, relief="solid", bordercolor=LINE)
    style.configure("TNotebook", background=BG, bordercolor=LINE)
    style.configure("TNotebook.Tab", background=SURFACE, foreground=MUTED, padding=(10, 6))
    style.map("TNotebook.Tab", background=[("selected", ELEVATED)], foreground=[("selected", CYAN)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=INK, bordercolor=LINE)
    style.configure("Treeview.Heading", background=ELEVATED, foreground=CYAN, font=("Segoe UI", 9, "bold"))
    _apply_windows_glass(root)


class Desktop:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.calls = CallControls(self)
        self.level = 0
        self.started = None
        self.pending_draft = ""
        self.last_visual = 0
        self.guide_step = 0
        root.title("Voice-control-agent  •  Windows")
        root.protocol("WM_DELETE_WINDOW", self.close)
        style_window(root)
        with Image.open(Path(__file__).with_name("agent.ico")) as icon:
            self.icon = ImageTk.PhotoImage(icon.resize((42, 42)))
        root.iconphoto(True, self.icon)
        self.output, self.muted = Output(), threading.Event()
        self.stop = self.job = None
        self.router_models = None
        self._auto_check_after: str | None = None
        self._last_auto_key = ""
        self.model_filter = tk.StringVar()
        self.closing = self.compact = False
        self.previous_task = ""
        self.last_phrase = self.last_proposal = ""
        self.shortcut_id = "explorer"
        self.page = ""
        self.usage = SessionUsage()
        self.hotkeys: GlobalHotkeys | None = None
        self.overlay = ScreenOverlay(root)
        self.hud = SkydiveHUD(self)
        p = load_preferences()
        self.prefs = p
        self.status = tk.StringVar(value="Ready")
        self.vendor = tk.StringVar(value=p.provider)
        self.model = tk.StringVar(value=p.model)
        self.profile = tk.StringVar(value=p.profile)
        self.key, self.jf_key, self.voice_key = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.endpoint = tk.StringVar()
        self.decision = tk.StringVar(value=next(k for k, v in DECIDERS.items() if v == p.decider))
        self.live = tk.BooleanVar()
        self.pin = tk.BooleanVar(value=p.always_on_top)
        self.hints = tk.BooleanVar(value=p.hints)
        self.confirm = tk.BooleanVar(value=p.confirm_every)
        self.history = tk.BooleanVar(value=p.remember_history)
        self.mask_windows = tk.BooleanVar(value=p.mask_other_windows)
        self.remember_keys = tk.BooleanVar(value=p.remember_keys)
        self.global_hotkeys = tk.BooleanVar(value=p.global_hotkeys)
        self.language_name = tk.StringVar(value=LANGUAGE_NAMES.get(p.language, "English"))
        self.action_speed = tk.StringVar(value=p.action_speed.title())
        self.guide_only = tk.BooleanVar(value=p.guide_only)
        self.cdp_port_var = tk.StringVar(value=str(p.cdp_port))
        self.show_cursors = tk.BooleanVar(value=p.show_cursors)
        self.background_badge = tk.BooleanVar(value=p.background_badge)
        self.cursor_spotlight = tk.BooleanVar(value=p.cursor_spotlight)
        self.voice_auto_run = tk.BooleanVar(value=p.voice_auto_run)
        self.win_bg = tk.BooleanVar(value=p.windows_background)
        self._prev_pointer: tuple[int, int] | None = None
        self._prev_pressed = False
        self.usage_text = tk.StringVar(value="")
        self.local_stt = tk.BooleanVar(value=p.local_stt)
        self.voice = tk.StringVar(value=p.voice)
        self.live_voice = tk.StringVar(value=p.live_voice)
        self.pace = tk.StringVar(value=p.pace)
        self.reduce = tk.BooleanVar(value=p.reduced_motion)
        self.caption = tk.StringVar(value="Live captions appear here during a call.")
        self.elapsed = tk.StringVar()
        self.rt_model = tk.StringVar(value=p.realtime_model)
        self.voice_mode = tk.StringVar(value=p.voice_mode)
        self.budget = tk.StringVar(value="0")
        self.values = {name: tk.StringVar(value=str(getattr(p, name))) for name in
                       ("max_turns", "max_seconds", "max_edge", "fps")}
        self.display = tk.StringVar()
        self.route_text, self.shortcut_text, self.privacy = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.readiness_text = tk.StringVar()
        self._header()
        self.body = ttk.Frame(root, padding=(18, 8, 10, 0))
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        self.pages = {name: ttk.Frame(self.body) for name in TABS}
        for pane in self.pages.values():
            pane.grid(row=0, column=0, sticky="nsew")
        self._guide()
        self._task()
        self._shortcuts()
        self._talk()
        self._models()
        self._controls()
        self._activity()
        self._mini()
        self.screens.current(min(p.display, len(self.screens["values"]) - 1))
        self._load_saved_keys()
        self.refresh_readiness()
        root.minsize(680, 560)
        self.show("Task" if p.guide_done else "Start")
        self.select(initial=True)
        self.pick_shortcut("explorer")
        self.root.attributes("-topmost", self.pin.get())
        self.apply_hotkeys()
        self.apply_language()
        for number, name in enumerate(TABS, 1):
            root.bind(f"<Control-Key-{number}>", lambda _, page=name: self.open_page(page))
        root.bind("<Control-m>", lambda _: self.mute.invoke())
        root.bind("<Control-Shift-space>", lambda _: self.toggle_mini())
        root.bind("<Escape>", self.stop_audio)
        self.append("Ready. Try a shortcut or choose a voice connection in Talk.\n")
        self._poll_after: str | None = self.root.after(30, self.poll)

    def _header(self):
        header = self.header = tk.Frame(self.root, bg=DARK, padx=18, pady=12)
        header.pack(fill="x")
        tk.Label(header, image=self.icon, bg=DARK).pack(side="left")
        tk.Label(header, text="Voice-control-agent", font=("Segoe UI", 15, "bold"), fg=INK,
                 bg=DARK).pack(side="left", padx=10)
        self.fold = tk.Button(header, text="Mini", command=self.toggle_mini, bg=SURFACE, fg=INK,
                              activebackground=ELEVATED, activeforeground=CYAN, relief="flat", bd=0,
                              highlightthickness=1, highlightbackground=LINE, padx=12, pady=5, cursor="hand2")
        self.fold.pack(side="right")
        self.hud_btn = tk.Button(header, text="Skydive HUD", command=self.hud.toggle, bg=ELEVATED, fg=CYAN,
                                 activebackground="#254570", activeforeground="white", relief="flat", bd=0,
                                 highlightthickness=1, highlightbackground=LINE, padx=12, pady=5, cursor="hand2")
        self.hud_btn.pack(side="right", padx=(0, 8))
        tk.Label(header, textvariable=self.status, font=("Segoe UI", 9, "bold"),
                 fg=CYAN, bg=DARK).pack(side="right", padx=(4, 12))
        self.header_orb = tk.Canvas(header, width=18, height=18, bg=DARK, bd=0, highlightthickness=0)
        self.header_orb.pack(side="right", padx=(6, 0))
        self.header_orb_ring = self.header_orb.create_oval(2, 2, 16, 16, outline=DARK, width=1)
        self.header_orb_dot = self.header_orb.create_oval(5, 5, 13, 13, fill=CYAN, outline=CYAN)
        self.nav = tk.Frame(self.root, bg="#0c1729", padx=10, pady=4, highlightthickness=1, highlightbackground=LINE)
        self.nav.pack(fill="x")
        self.tabs = {}
        for name in TABS:
            tab = tk.Button(self.nav, text=name, command=lambda n=name: self.show(n), relief="flat",
                            bg="#0c1729", fg=MUTED, bd=0, highlightthickness=0, padx=12, pady=8, cursor="hand2",
                            activebackground=ELEVATED, activeforeground=CYAN, font=("Segoe UI", 10, "bold"))
            tab.pack(side="left", expand=True, fill="x", padx=2)
            self.tabs[name] = tab

    def _guide(self):
        page = self.pages["Start"]
        self.hero = Signal(page, height=108, welcome=True)
        self.hero.pack(fill="x", padx=(0, 8), pady=(9, 12))
        steps = row(page, 0)
        self.steps = []
        for i, title in enumerate(("Try a shortcut", "Check sound", "Connect")):
            b = button(steps, f"0{i+1}    {title}", lambda i=i: self.guide(i))
            b.grid(row=0, column=i, sticky="ew", padx=(0, 8))
            steps.columnconfigure(i, weight=1, uniform="step")
            self.steps.append(b)
        self.guide_title = ttk.Label(page, style="Heading.TLabel")
        self.guide_title.pack(anchor="w", pady=(15, 4))
        self.guide_text = label(page, wraplength=514, justify="left")
        self.guide_text.pack(anchor="w")
        actions = row(page, 10)
        self.guide_action = button(actions, "", self.try_step, "Primary.")
        self.guide_action.pack(side="left")
        self.guide_next = button(actions, "Next", lambda: self.guide(self.guide_step + 1))
        self.guide_next.pack(side="left", padx=7)
        self.guide_skip = button(actions, "Skip setup", lambda: self.finish_guide("Task"))
        self.guide_skip.pack(side="right", padx=(0, 8))
        self.guide_tip = ttk.Label(page, style="Card.TLabel", wraplength=500)
        self.guide_tip.pack(fill="x", padx=(0, 8), pady=3)
        ready_box = ttk.Frame(page)
        ready_box.pack(fill="x", padx=(0, 8), pady=(8, 2))
        self.readiness_label = label(ready_box, "System readiness", font=("Segoe UI", 9, "bold"))
        self.readiness_label.pack(anchor="w")
        label(ready_box, textvariable=self.readiness_text, mini=True, wraplength=520, justify="left").pack(anchor="w", pady=(2, 4))
        quick = row(ready_box, 2)
        self.refresh_check_btn = button(quick, "Refresh check", self.refresh_readiness)
        self.refresh_check_btn.pack(side="left")
        self.start_browser_btn = button(quick, "AI Browser", self.launch_browser)
        self.start_browser_btn.pack(side="left", padx=6)
        self.swarm_demo_btn = button(quick, "3-Agent Swarm", self.play_swarm_demo)
        self.swarm_demo_btn.pack(side="left")
        self.open_task_btn = button(quick, "Open Task", lambda: self.finish_guide("Task"))
        self.open_task_btn.pack(side="right")
        self.guide(0)

    def guide(self, step):
        if step >= 3:
            self.finish_guide("Models")
            return
        self.guide_step = step
        for i, tile in enumerate(self.steps):
            tile.configure(style="Primary.TButton" if step == i else "Tile.TButton")
        title, detail, action = [
            ("Open File Explorer", "Try a local preview of Win+E. No keys are sent, no screenshot is taken "
             "and you do not need an account.", "Preview Win+E"),
            ("Check your microphone", "Speak for four seconds. This local test shows the input level. "
             "It never saves or uploads your audio.", "Test microphone"),
            ("Choose how to start", "Open Talk to connect GPT-Live with an OpenAI API key, or Models to choose "
             "a desktop agent. You approve each live task. Press Esc twice to stop desktop input.", "Set up Talk"),
        ][step]
        self.guide_title.configure(text=title)
        self.guide_text.configure(text=detail)
        self.guide_tip.configure(text=[
            "Try saying “Open File Explorer” in Talk, then approve Win+E during the call.",
            "Ctrl+M toggles mute during calls. Press Esc twice to end a call with this panel focused.",
            "Ctrl+1 through Ctrl+6 switch tabs. Ctrl+Shift+Space toggles the mini panel.",
        ][step])
        self.guide_action.configure(text=action)
        self.guide_next.configure(text="Choose model" if step == 2 else "Next   ›")

    def try_step(self):
        if self.guide_step == 0:
            self.pick_shortcut("explorer")
            self.start("shortcut")
        elif self.guide_step == 1:
            self.start("mic_check")
        else:
            self.finish_guide("Talk")

    def finish_guide(self, destination):
        self.prefs = replace(self.prefs, guide_done=True)
        try:
            save_preferences(self.prefs)
        except OSError:
            self.append("Could not save setup progress. You can still use all tabs.\n")
        self.show(destination)

    def _task(self):
        page = self.pages["Task"]
        r = row(page)
        self.choices = field(r, "Provider", self.vendor, PROVIDERS, 18)
        self.choices.bind("<<ComboboxSelected>>", self.select)
        self.screens = field(r, "Display", self.display, self.screen_names(), 18)
        self.mic = button(r, "Dictate", lambda: self.start("dictate"))
        self.mic.pack(side="right", anchor="s", padx=(0, 8))
        self.workspace = Workspace(page, self.model_changed, self.set_task,
                                   on_manage=lambda: open_workflows_dialog(self))
        self.workspace.pack(fill="x", padx=(0, 8), pady=3)
        r = row(page, 3)
        self.what_label = label(r, "What should I do?")
        self.what_label.pack(side="left")
        self.recent = combo(r, tk.StringVar(), [], 21)
        self.recent.bind("<<ComboboxSelected>>", lambda _: self.set_task(self.recent.get()))
        self.load_history()
        self.browser_btn = button(r, "AI Browser", self.launch_browser)
        self.browser_btn.pack(side="right", padx=(6, 8))
        self.task = tk.Text(page, height=3, width=54, font=("Segoe UI", 12), wrap="word", padx=12, pady=10,
                            relief="flat", highlightthickness=1, highlightbackground=LINE, bg="#101d32",
                            fg=INK, insertbackground=CYAN, highlightcolor=BLUE, undo=True)
        self.task.pack(fill="both", expand=True, padx=(0, 8), pady=(2, 5))
        self.task.bind("<<Modified>>", self.task_changed)
        label(page, textvariable=self.route_text, foreground=BLUE, wraplength=538).pack(anchor="w", pady=3)
        label(page, textvariable=self.privacy, mini=True, wraplength=530).pack(anchor="w")
        r = row(page, 9)
        self.control = ttk.Checkbutton(r, text="Allow input once", variable=self.live, command=self.update_mode)
        self.control.pack(side="left")
        self.guide_chk = ttk.Checkbutton(r, text="Guide only (Tutor)", variable=self.guide_only,
                                         command=self.update_mode)
        self.guide_chk.pack(side="left", padx=(8, 0))
        self.history_btn = button(r, "History…", lambda: open_history_dialog(self))
        self.history_btn.pack(side="left", padx=8)
        self.run = button(r, "Run demo", self.start, "Primary.")
        self.run.pack(side="right", padx=(6, 8))
        self.team = button(r, "Team plan", lambda: self.start("team"))
        self.team.pack(side="right")

    def _shortcuts(self):
        page = self.pages["Shortcuts"]
        label(page, "Choose one shortcut. No screenshot or planner call is needed.").pack(anchor="w", pady=6)
        tiles = row(page)
        self.tiles = {}
        for i, (key, action) in enumerate(ACTIONS.items()):
            b = button(tiles, f"{action.label}\n{action.shortcut}", lambda k=key: self.pick_shortcut(k), "Tile.")
            b.grid(row=i // 4, column=i % 4, sticky="ew", padx=(0, 8), pady=4)
            tiles.columnconfigure(i % 4, weight=1, uniform="actions")
            self.tiles[key] = b
        r = row(page)
        self.request = ttk.Entry(r)
        self.request.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.request.insert(0, "Open File Explorer")
        button(r, "Suggest", lambda: self.start("suggest")).pack(side="right", padx=(0, 8))
        self.suggest_note = label(page, mini=True, wraplength=520)
        self.suggest_note.pack(anchor="w")
        r = row(page)
        label(r, textvariable=self.shortcut_text, foreground=BLUE).pack(side="left")
        button(r, "Run shortcut", lambda: self.start("shortcut", apply=True), "Primary.").pack(side="right", padx=8)
        button(r, "Preview", lambda: self.start("shortcut")).pack(side="right")

    def _talk(self):
        page = self.pages["Talk"]
        self.wave = Signal(page, 76)
        self.wave.pack(fill="x", padx=(0, 8), pady=(6, 3))
        r = row(page, 4)
        self.mode_choice = field(r, "Conversation", self.voice_mode, MODES, 17)
        self.mode_choice.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.voice_widget = field(r, "Voice", self.voice, VOICES, 12)
        self.voice_display = field(r, "Share display", self.display, self.screens["values"], 16)
        self.rt_row = row(page, 4)
        self.rt_widget = field(self.rt_row, "Realtime model", self.rt_model, REALTIME_MODELS, 24)
        self.pace_box = field(self.rt_row, "Turn detection", self.pace, ("Natural", "Fast", "Patient"), 16)
        self.voice_row = row(page, 4)
        self.voice_field = field(self.voice_row, "", self.voice_key, secret=True)
        self.voice_label = self.voice_field.master.winfo_children()[0]
        self.test_mic = button(self.voice_row, "Test mic", lambda: self.start("mic_check"))
        self.test_mic.pack(side="right", anchor="s", padx=(0, 8))
        self.whisper = ttk.Checkbutton(page, text="Use local whisper.cpp for dictation and selected-model chat",
                                       variable=self.local_stt, command=self.refresh)
        self.whisper.pack(anchor="w", pady=2)
        self.voice_auto_chk = ttk.Checkbutton(
            page,
            text="Hands-free: auto-run task right after voice dictation",
            variable=self.voice_auto_run,
        )
        self.voice_auto_chk.pack(anchor="w", pady=2)
        self.audio_info = label(page, mini=True, wraplength=520)
        self.audio_info.pack(anchor="w", pady=3)
        self.captions = ttk.Label(page, textvariable=self.caption, style="Card.TLabel",
                                  wraplength=514, anchor="w", justify="left")
        self.call_row = r = row(page, 7)
        self.call = button(r, "Start conversation", lambda: self.start(self.chat_kind()), "Primary.")
        self.call.pack(side="left")
        self.mute = button(r, "Mute", self.toggle_mute)
        self.mute.pack(side="left", padx=5)
        self.share_screen = button(r, "Share screen…", self.calls.snapshot)
        self.share_screen.pack(side="left")
        self.work = button(r, "Work…", self.calls.work, "Primary.")
        self.draft = button(r, "Use last request", self.use_phrase)
        self.draft.pack(side="right", padx=(0, 8))
        self.send_key = button(page, "", self.calls.shortcut, "Primary.")
        self.voice_options = row(page, 1)
        self.talk_save = button(self.voice_options, "Save settings", self.save)
        self.talk_save.pack(side="left")
        self.link_openai = button(self.voice_options, "Use OpenAI for screen tasks", self.link_vision)

    def _models(self):
        page = self.pages["Models"]
        r = row(page)
        self.provider_choice = field(r, "Provider", self.vendor, PROVIDERS, 18)
        self.provider_choice.bind("<<ComboboxSelected>>", self.select)
        self.profiles = field(r, "Routing", self.profile, PROFILES, 12)
        self.profiles.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.deciders = field(r, "Action checks", self.decision, DECIDERS, 16)
        self.deciders.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        r = row(page)
        self.model_box = field(r, "Model ID  ·  choose Custom to edit", self.model, values=[], width=28)
        self.model_box.bind("<<ComboboxSelected>>", self.model_changed)
        self.model_box.bind("<KeyRelease>", self.model_changed)
        self.model_filter_box = field(r, "Filter models  ·  e.g. claude, gpt, :free", self.model_filter, width=16)
        self.model_filter_box.bind("<KeyRelease>", lambda _: self._refresh_model_values())
        self.jf_box = field(r, "TypeSafe Jev key", self.jf_key, width=15, secret=True)
        self.key_row = row(page)
        self.key_box = field(self.key_row, "Provider API key  ·  session only", self.key, secret=True)
        self.key_box.bind("<KeyRelease>", self._on_key_edited)
        self.check = button(self.key_row, "Check API", lambda: self.start("check"), "Accent.")
        self.login = button(self.key_row, "Sign in with ChatGPT", self.sign_in, "Accent.")
        self.account = button(self.key_row, "Check sign-in", self.check_signin)
        self.cli_help = button(self.key_row, "Copy CLI install", self.copy_cli_install)
        self.address_row = ttk.Frame(page)
        self.address = field(self.address_row, "Trusted API base URL  ·  e.g. http://localhost:8000/v1", self.endpoint, width=36)
        self.model_note = label(page, mini=True, wraplength=560)
        self.model_note.pack(anchor="w", pady=6)
        self.save_keys_chk = ttk.Checkbutton(
            page,
            text="Save API keys securely in Windows Credential Manager",
            variable=self.remember_keys,
        )
        self.save_keys_chk.pack(anchor="w")
        r = row(page)
        self.probe = button(r, "Test vision", lambda: self.start("probe"))
        self.probe.pack(side="left")
        self.env_btn = button(r, "Load env keys", self.load_env_keys)
        self.env_btn.pack(side="left", padx=(6, 0))
        self.detect_local_btn = button(r, "Detect local AI", self.detect_local_ai)
        self.detect_local_btn.pack(side="left", padx=6)
        self.clear_keys_btn = button(r, "Clear saved keys", self.clear_saved_keys)
        self.clear_keys_btn.pack(side="left")
        self.models_save = button(r, "Save settings", self.save, "Primary.")
        self.models_save.pack(side="right", padx=(0, 8))

    def _controls(self):
        page = self.pages["Controls"]
        r = row(page)
        for title, key, values in (
            ("Turns", "max_turns", (1, 3, 6, 10, 15, 25)),
            ("Time limit (s)", "max_seconds", (30, 60, 120, 180, 300, 600)),
            ("Capture fps", "fps", ("2.0", "4.0", "6.0", "8.0", "10.0")),
        ):
            field(r, title, self.values[key], values, 12)
        r = row(page)
        field(r, "Max image edge (px)", self.values["max_edge"], (768, 1024, 1280, 1600, 1920), 14)
        field(r, "OpenRouter stop ($)", self.budget, ("0", "0.01", "0.05", "0.10", "0.50", "1"), 14)
        self.lang_box = field(r, "Interface language", self.language_name, tuple(LANGUAGES), 12)
        self.lang_box.bind("<<ComboboxSelected>>", lambda _: self.apply_language())
        r = row(page)
        self.speed_box = field(r, "Action speed", self.action_speed, ("Deliberate", "Balanced", "Fast"), 12)
        box = ttk.Frame(r)
        box.pack(side="left", padx=(0, 12))
        label(box, "Browser CDP port", mini=True).pack(anchor="w")
        ttk.Entry(box, textvariable=self.cdp_port_var, width=10).pack(anchor="w")
        label(page, "Stops before the next call based on reported usage. A single call can exceed the amount.",
              mini=True, wraplength=520).pack(anchor="w", pady=2)
        self.mask_chk = ttk.Checkbutton(
            page,
            text="Mask other windows when a specific window is selected (privacy)",
            variable=self.mask_windows,
            command=self.update_mode,
        )
        self.mask_chk.pack(anchor="w")
        self.hotkeys_chk = ttk.Checkbutton(
            page,
            text="Enable global hotkeys (Ctrl+Alt+D dictate, Ctrl+Alt+M mute, Ctrl+Alt+Space mini)",
            variable=self.global_hotkeys,
            command=self.apply_hotkeys,
        )
        self.hotkeys_chk.pack(anchor="w")
        self.cursors_chk = ttk.Checkbutton(
            page,
            text="Show live AI agent cursors & click ripples",
            variable=self.show_cursors,
        )
        self.cursors_chk.pack(anchor="w")
        self.bg_badge_chk = ttk.Checkbutton(
            page,
            text="Show floating background status orb when talking or acting",
            variable=self.background_badge,
        )
        self.bg_badge_chk.pack(anchor="w")
        self.spotlight_chk = ttk.Checkbutton(
            page,
            text="Always show live mouse cursor spotlight & click rings",
            variable=self.cursor_spotlight,
            command=self.apply_pointer_spotlight,
        )
        self.spotlight_chk.pack(anchor="w")
        self.win_bg_chk = ttk.Checkbutton(
            page,
            text="Windows Preview Background mode (act on selected window without moving mouse)",
            variable=self.win_bg,
        )
        self.win_bg_chk.pack(anchor="w")
        for title, var in (("Ask before every pointer or keyboard action", self.confirm),
                           ("Use native Windows control positions when available", self.hints),
                           ("Keep this panel on top", self.pin),
                           ("Reduce motion", self.reduce),
                           ("Remember up to 12 recent tasks on this PC", self.history)):
            ttk.Checkbutton(page, text=title, variable=var,
                            command=self.apply_pin if var is self.pin else None).pack(anchor="w")
        r = row(page)
        self.clear_hist_btn = button(r, "Clear history", self.clear)
        self.clear_hist_btn.pack(side="left")
        self.ctrl_history_btn = button(r, "History…", lambda: open_history_dialog(self))
        self.ctrl_history_btn.pack(side="left", padx=6)
        self.ctrl_workflows_btn = button(r, "Manage workflows…", lambda: open_workflows_dialog(self))
        self.ctrl_workflows_btn.pack(side="left", padx=6)
        self.ctrl_save = button(r, "Save settings", self.save, "Primary.")
        self.ctrl_save.pack(side="right", padx=8)

    def _activity(self):
        self.footer = ttk.Frame(self.root, padding=(18, 0, 18, 15))
        self.footer.pack(fill="x")
        r = row(self.footer)
        self.activity_label = label(r, "Activity", font=("Segoe UI", 10, "bold"))
        self.activity_label.pack(side="left")
        label(r, textvariable=self.elapsed, mini=True, foreground=BLUE).pack(side="left", padx=10)
        label(r, textvariable=self.usage_text, mini=True, foreground=BLUE).pack(side="left", padx=6)
        self.cancel = button(r, "Stop", self.cancel_task, "Alert.")
        self.cancel.pack(side="right")
        self.esc_label = label(r, "Esc twice stops desktop actions", mini=True)
        self.esc_label.pack(side="right", padx=10)
        self.log = ScrolledText(self.footer, font=("Consolas", 9), width=61, height=5, wrap="word", relief="flat",
                                padx=12, pady=10, bg=DARK, fg="#dbeaff", insertbackground=CYAN,
                                highlightthickness=1, highlightbackground=LINE, state="disabled")
        self.log.pack(fill="both", expand=True)
        for role, color in {"Browser": "#80d2ff", "Office": "#63efb3", "Research": "#cfaeff",
                            "Developer": "#ffce72", "Supervisor": "#ff819e", "assistant": CYAN,
                            "user": "#d7ccff", "error": "#ffa9b8"}.items():
            self.log.tag_configure(role, foreground=color)

    def _mini(self):
        self.bar = ttk.Frame(self.root, padding=12)
        self.mini_wave = Signal(self.bar, height=58, small=True)
        self.mini_wave.pack(fill="x")
        self.mini_note = label(self.bar, textvariable=self.route_text, mini=True, wraplength=405)
        self.mini_note.pack(anchor="w", pady=(6, 0))
        r = row(self.bar)
        self.mini_dictate = button(r, "Dictate", lambda: self.start("dictate"))
        self.mini_dictate.pack(side="left")
        self.mini_call = button(r, "Talk", lambda: self.start(self.chat_kind()))
        self.mini_call.pack(side="left", padx=5)
        self.mini_mute = button(r, "Mute", self.toggle_mute)
        self.mini_mute.pack(side="left")
        self.mini_work = button(r, "Work…", self.calls.work, "Primary.")
        self.mini_stop = button(r, "Stop", self.cancel_task, "Alert.")
        self.mini_stop.pack(side="right")
        self.mini_key = button(self.bar, "", self.calls.shortcut, "Primary.")

    @staticmethod
    def screen_names():
        from .capture.displays import list_displays

        result = ["Under pointer"]
        try:
            result += [f"{i} · {d.width_pt:.0f}×{d.height_pt:.0f}" for i, d in enumerate(list_displays(), 1)]
        except Exception:
            pass  # The session reports any capture error before sending input.
        return result

    def show(self, name):
        if name != self.page:
            self.live.set(False)
            self.update_mode()
        self.page = name
        for tab, b in self.tabs.items():
            b.configure(fg=CYAN if name == tab else MUTED, bg=ELEVATED if name == tab else "#0c1729")
        self.pages[name].tkraise()
        self.last_visual = 0

    def open_page(self, page):
        if self.compact:
            self.toggle_mini()
        self.show(page)

    def stop_audio(self, event):
        if self.job and self.job.kind in (*CHAT, "dictate", "mic_check") and self.stop.on_escape(time.monotonic()):
            self.cancel_task()

    def link_vision(self):
        if self.stop or self.provider() != "fake":
            return
        self.vendor.set("OpenAI")
        self.select()
        self.key.set(self.voice_key.get())
        self.append("OpenAI selected for voice and screen tasks. Review the model under Models.\n")

    def toggle_mini(self):
        self.compact = not self.compact
        if self.compact:
            for widget in (self.nav, self.body, self.footer):
                widget.pack_forget()
            self.bar.pack(fill="x")
            self.root.minsize(1, 1)
        else:
            self.bar.pack_forget()
            self.nav.pack(fill="x")
            self.body.pack(fill="both", expand=True)
            self.footer.pack(fill="x")
            self.root.minsize(680, 560)
        lang = LANGUAGES.get(self.language_name.get(), "en")
        self.fold.configure(text=tr(lang, "btn.expand" if self.compact else "btn.mini"))
        self.last_visual = 0
        self.root.geometry("")
        self.apply_pin()

    def apply_pin(self):
        self.root.attributes("-topmost", self.compact or self.pin.get())

    def apply_hotkeys(self):
        if self.hotkeys is not None:
            self.hotkeys.stop()
            self.hotkeys = None
        if self.global_hotkeys.get() and sys.platform == "win32":
            self.hotkeys = GlobalHotkeys(lambda act: self.output.events.put(("hotkey", act))).start()
            if self.hotkeys.error:
                self.append(self.hotkeys.error + "\n")

    def apply_language(self):
        lang = LANGUAGES.get(self.language_name.get(), "en")
        for tab, btn in self.tabs.items():
            btn.configure(text=tr(lang, f"nav.{tab}", tab))
        self.fold.configure(text=tr(lang, "btn.expand" if self.compact else "btn.mini"))
        self.hud_btn.configure(text=tr(lang, "btn.hud"))
        self.browser_btn.configure(text=tr(lang, "btn.browser"))
        self.start_browser_btn.configure(text=tr(lang, "btn.browser"))
        self.swarm_demo_btn.configure(text=tr(lang, "btn.swarm_demo"))
        self.refresh_check_btn.configure(text=tr(lang, "btn.refresh_check"))
        self.open_task_btn.configure(text=tr(lang, "btn.open_task"))
        self.readiness_label.configure(text=tr(lang, "lbl.readiness"))
        self.env_btn.configure(text=tr(lang, "btn.import_env"))
        self.detect_local_btn.configure(text=tr(lang, "btn.detect_local"))
        self.cancel.configure(text=tr(lang, "btn.stop"))
        self.team.configure(text=tr(lang, "btn.team"))
        self.history_btn.configure(text=tr(lang, "btn.history"))
        self.ctrl_history_btn.configure(text=tr(lang, "btn.history"))
        self.ctrl_workflows_btn.configure(text=tr(lang, "btn.workflows"))
        self.clear_hist_btn.configure(text=tr(lang, "btn.clear_history"))
        self.clear_keys_btn.configure(text=tr(lang, "btn.clear_keys"))
        for btn in (self.talk_save, self.models_save, self.ctrl_save):
            btn.configure(text=tr(lang, "btn.save"))
        self.what_label.configure(text=tr(lang, "lbl.what"))
        self.activity_label.configure(text=tr(lang, "lbl.activity"))
        self.esc_label.configure(text=tr(lang, "lbl.esc"))
        self.control.configure(text=tr(lang, "lbl.allow_once"))
        self.guide_chk.configure(text=tr(lang, "chk.guide"))
        self.mask_chk.configure(text=tr(lang, "chk.mask"))
        self.hotkeys_chk.configure(text=tr(lang, "chk.hotkeys"))
        self.cursors_chk.configure(text=tr(lang, "chk.cursors"))
        self.bg_badge_chk.configure(text=tr(lang, "chk.bg_badge"))
        self.spotlight_chk.configure(text=tr(lang, "chk.spotlight"))
        self.voice_auto_chk.configure(text=tr(lang, "chk.voice_auto"))
        self.win_bg_chk.configure(text=tr(lang, "chk.win_bg"))
        self.save_keys_chk.configure(text=tr(lang, "chk.keys"))
        self.mic.configure(text=tr(lang, "btn.dictate_local" if self.local_stt.get() else "btn.dictate"))
        self.hud.apply_language(lang)
        self.update_mode()

    def refresh_readiness(self):
        displays = max(0, len(self.screens["values"]) - 1)
        browser = find_browser_executable()
        browser_str = Path(browser).name if browser else "none detected (install Chrome/Edge/Brave)"
        env_hits = [var for names in KEY_ENV_FOR.values() for var in names if os.environ.get(var)]
        env_hits = list(dict.fromkeys(env_hits))
        if self.key.get().strip():
            key_str = "Provider key set in session"
        elif env_hits:
            key_str = f"Env ready ({', '.join(env_hits[:3])})"
        else:
            key_str = "No API key loaded yet (Demo offline & Shortcuts work without a key)"
        self.readiness_text.set(
            f"Displays: {displays}  ·  AI Browser: {browser_str}  ·  CDP port: {self._cdp_port()}\n{key_str}"
        )

    def load_env_keys(self):
        if self.stop:
            return
        env = dict(os.environ)
        env_file = Path.home() / ".freefall" / ".env"
        if env_file.is_file():
            try:
                from dotenv import dotenv_values
                for k, v in dotenv_values(env_file).items():
                    if k and v and k not in env:
                        env[k] = v
            except Exception:
                pass
        vendor = self.provider()
        loaded = []
        for var in KEY_ENV_FOR.get(vendor, ()):
            val = (env.get(var) or "").strip()
            if val:
                self.key.set(val)
                loaded.append(f"${var}")
                break
        if (val := (env.get("OPENAI_API_KEY") or "").strip()) and not self.voice_key.get().strip():
            self.voice_key.set(val)
            if "$OPENAI_API_KEY" not in loaded:
                loaded.append("$OPENAI_API_KEY (Talk)")
        if (val := (env.get("TYPESAFE_API_KEY") or "").strip()) and not self.jf_key.get().strip():
            self.jf_key.set(val)
            loaded.append("$TYPESAFE_API_KEY")
        if vendor == "openai-compatible" and (url := (env.get("OPENAI_BASE_URL") or "").strip()):
            self.endpoint.set(url)
            loaded.append("$OPENAI_BASE_URL")
        self.refresh_readiness()
        if loaded:
            self.append(f"Loaded environment variables: {', '.join(loaded)}.\n")
            if vendor == "openrouter" and self.key.get().strip().startswith("sk-or-"):
                self._auto_voice_for_openrouter()
                self._schedule_openrouter_check(delay_ms=60)
        else:
            self.append(f"No matching environment variables found for {self.vendor.get()}.\n")

    def _openrouter_model_values(self) -> list[str]:
        models = prioritize_openrouter_models(self.router_models)
        flt = self.model_filter.get().strip().lower()
        if flt:
            tokens = flt.split()
            models = [m for m in models if all(tok in m.lower() for tok in tokens)]
        return models

    def _refresh_model_values(self) -> None:
        if self.provider() == "openrouter":
            self.model_box.configure(values=self._openrouter_model_values())

    def _auto_voice_for_openrouter(self) -> None:
        if (
            self.provider() == "openrouter"
            and self.voice_mode.get() == "GPT-Live"
            and not self.voice_key.get().strip()
            and not os.environ.get("OPENAI_API_KEY")
        ):
            self.voice_mode.set("Selected model")
            self.append("Talk switched to Selected model so voice works directly with your OpenRouter key.\n")

    def _on_key_edited(self, _event=None) -> None:
        if self.provider() != "openrouter" or self.stop:
            return
        key = self.key.get().strip()
        if key.startswith("sk-or-") and len(key) >= 16 and key != self._last_auto_key:
            self._auto_voice_for_openrouter()
            self._schedule_openrouter_check(delay_ms=450)

    def _schedule_openrouter_check(self, delay_ms: int = 450) -> None:
        if self._auto_check_after is not None:
            try:
                self.root.after_cancel(self._auto_check_after)
            except tk.TclError:
                pass
            self._auto_check_after = None
        if not self.closing:
            self._auto_check_after = self.root.after(delay_ms, self._run_auto_openrouter_check)

    def _run_auto_openrouter_check(self) -> None:
        self._auto_check_after = None
        if self.closing or self.stop or self.provider() != "openrouter":
            return
        key = self.key.get().strip()
        if not (key.startswith("sk-or-") and len(key) >= 16) or key == self._last_auto_key:
            return
        self._last_auto_key = key
        if self.remember_keys.get() and keystore_supported():
            save_secret("openrouter", key)
        self.start("check")

    def detect_local_ai(self):
        if self.stop:
            return
        self.status.set("Checking local AI")

        def probe():
            import httpx

            found = None
            with httpx.Client(timeout=0.7) as client:
                try:
                    r = client.get("http://127.0.0.1:11434/api/tags")
                    if r.status_code == 200:
                        models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
                        found = ("Ollama", models[0] if models else "")
                except Exception:
                    pass
                if found is None:
                    try:
                        r = client.get("http://127.0.0.1:1234/v1/models")
                        if r.status_code == 200:
                            models = [m.get("id", "") for m in r.json().get("data", []) if m.get("id")]
                            found = ("LM Studio", models[0] if models else "")
                    except Exception:
                        pass
            self.output.events.put(("local_ai", found))

        threading.Thread(target=probe, daemon=True).start()

    def _load_saved_keys(self):
        if not self.remember_keys.get() or not keystore_supported():
            return
        vendor = self.provider()
        if vendor in ("openai", "openrouter", "anthropic", "gemini", "openai-compatible") and not self.key.get():
            self.key.set(load_secret(vendor))
        if not self.voice_key.get():
            self.voice_key.set(load_secret("voice_openai"))
        if not self.jf_key.get():
            self.jf_key.set(load_secret("typesafe"))

    def clear_saved_keys(self):
        if not keystore_supported():
            self.append("Credential Manager is available on Windows.\n")
            return
        clear_all_secrets()
        self.remember_keys.set(False)
        self.append("Saved keys removed from Windows Credential Manager.\n")

    def load_history(self):
        self.recent.configure(values=recent_tasks())
        self.recent.set("Recent tasks")
        if self.recent["values"]:
            self.recent.pack(side="right", padx=(0, 8))
        else:
            self.recent.pack_forget()

    def clear(self):
        try:
            clear_history()
            self.load_history()
            self.append("Recent tasks cleared. Session logs and the task database are separate.\n")
        except OSError:
            self.append("Unable to remove recent tasks.\n")

    def save(self):
        if self.stop:
            return
        lang = LANGUAGES.get(self.language_name.get(), "en")
        p = Preferences(provider=self.vendor.get(), model=self.model.get().strip(), profile=self.profile.get(),
                        decider=DECIDERS[self.decision.get()], display=self.screens.current(),
                        guide_done=True, reduced_motion=self.reduce.get(), pace=self.pace.get(),
                        live_voice=self.live_voice.get(),
                        voice=self.voice.get(), realtime_model=self.rt_model.get(), hints=self.hints.get(),
                        voice_mode=self.voice_mode.get(), local_stt=self.local_stt.get(),
                        confirm_every=self.confirm.get(), always_on_top=self.pin.get(),
                        remember_history=self.history.get(),
                        mask_other_windows=self.mask_windows.get(),
                        remember_keys=self.remember_keys.get(),
                        global_hotkeys=self.global_hotkeys.get(),
                        language=lang,
                        action_speed=(self.action_speed.get().strip().title() or "Balanced"),
                        guide_only=self.guide_only.get(),
                        cdp_port=self._cdp_port(),
                        show_cursors=self.show_cursors.get(),
                        background_badge=self.background_badge.get(),
                        cursor_spotlight=self.cursor_spotlight.get(),
                        voice_auto_run=self.voice_auto_run.get(),
                        windows_background=self.win_bg.get(),
                        **self.limits())
        try:
            save_preferences(p)
        except OSError:
            self.append("Cannot save preferences. Check your profile folder.\n")
            return
        self.prefs = p
        self.load_history()
        saved_vault = False
        if p.remember_keys and keystore_supported():
            vendor = self.provider()
            if vendor in ("openai", "openrouter", "anthropic", "gemini", "openai-compatible"):
                saved_vault = save_secret(vendor, self.key.get().strip()) or saved_vault
            if self.voice_key.get().strip():
                saved_vault = save_secret("voice_openai", self.voice_key.get().strip()) or saved_vault
            if self.jf_key.get().strip():
                saved_vault = save_secret("typesafe", self.jf_key.get().strip()) or saved_vault
        if saved_vault:
            self.append("Saved preferences and encrypted keys in Windows Credential Manager.\n")
        else:
            self.append("Saved preferences. Keys, custom URLs, live input and the dollar limit stay session-only.\n")

    def limits(self):
        return {key: (float if key == "fps" else int)(v.get()) for key, v in self.values.items()}

    def text(self):
        return self.task.get("1.0", "end-1c").strip()

    def set_task(self, text):
        self.task.configure(state="normal")
        self.task.delete("1.0", "end")
        self.task.insert("1.0", text)
        self.task.edit_modified(False)
        self.live.set(False)
        self.update_mode()

    def task_changed(self, event):
        if self.task.edit_modified():
            self.task.edit_modified(False)
            self.live.set(False)
            self.update_mode()

    def provider(self):
        return split_spec(PROVIDERS[self.vendor.get()])[0]

    def select(self, event=None, *, initial=False):
        vendor, default = split_spec(PROVIDERS[self.vendor.get()])
        if not initial:
            self.key.set("")
            self._last_auto_key = ""
            self.model_filter.set("")
            self.profile.set("Auto")
            self.model.set(default)
            self.decision.set("Local rules")
            self._load_saved_keys()
        if vendor == "fake":
            if self.text() != DEMO:
                self.previous_task = self.text()
            self.set_task(DEMO)
        elif self.text() == DEMO:
            self.set_task(self.previous_task)
        self.live.set(False)
        self.refresh()
        if not initial and vendor == "openrouter" and self.key.get().strip().startswith("sk-or-"):
            self._auto_voice_for_openrouter()
            self._schedule_openrouter_check(delay_ms=100)

    def model_changed(self, event=None):
        if event is not None:
            vendor = self.provider()
            chosen = self.model.get().strip()
            if vendor in PRESETS and chosen and chosen not in PRESETS[vendor]:
                self.profile.set("Custom")
                self.model_box.configure(state="normal")
        self.live.set(False)
        self.update_mode()

    def chat_kind(self):
        return MODES[self.voice_mode.get()]

    def display_name(self, target):
        return "window's monitor" if target and self.screens.current() == 0 else self.display.get()

    def _update_model_note(self):
        if not hasattr(self, "model_note"):
            return
        vendor = self.provider()
        jev = self.decision.get() == "TypeSafe Jev"
        notes = {
            "codex": "Uses your ChatGPT Plus/Pro subscription via Codex CLI. Voice API usage is billed separately.",
            "claude-cli": "Uses your Claude Pro/Max subscription via Claude Code CLI (`claude auth login`). No Anthropic API billing.",
            "ollama": "Start Ollama locally and enter the name of an installed vision model.",
            "lmstudio": "Start the local server in LM Studio and enter the loaded vision model ID.",
            "fake": "Pick a provider for your own tasks. Shortcuts work offline with no key.",
            "openrouter": "Paste your sk-or- key to auto-verify and load all vision & Computer-Use models (use Filter to search).",
            "openai-compatible": "Use a trusted Chat Completions server. Remote servers require HTTPS.",
        }
        chosen = self.model.get().strip().removeprefix("openrouter:")
        if vendor == "openrouter" and chosen in OPENROUTER_MODEL_NOTES:
            note = f"{chosen} — {OPENROUTER_MODEL_NOTES[chosen]}"
        else:
            note = notes.get(vendor, "Choose Auto for task-based routing, or Custom to enter a vision model ID.")
        if jev:
            note += " TypeSafe Jev may receive text and images. In Auto, Jev can also select Fast."
        self.model_note.configure(text=note)

    def update_mode(self):
        lang = LANGUAGES.get(self.language_name.get(), "en")
        vendor = self.provider()
        demo = vendor == "fake"
        live = self.live.get()
        target = self.workspace.target if not demo else None
        app_profile = family_for(target.exe) if target else ""
        try:
            exact = window_action(target, self.text()) if target else ACTIONS.get(exact_action(self.text()))
            if not exact and not target:
                custom = custom_shortcut_for("*", self.text())
                if custom:
                    exact = QuickAction(custom[1][0], "press " + custom[0], custom[1])
        except ValueError as exc:
            self.route_text.set("Check the selected window")
            self.privacy.set(str(exc))
            return
        prof = self.profile.get()
        manual = self.model.get()
        if (vendor == "openrouter" and prof != "Custom" and self.router_models is not None
                and PRESETS["openrouter"][1] not in self.router_models):
            live_slug = pick_live_openrouter_model(self.router_models, self.text(), prof)
            if live_slug:
                prof, manual = "Custom", live_slug
                self.model.set(live_slug)
        route = select_model(vendor, self.text(), prof, manual, app_profile=app_profile)
        if prof != "Custom" and vendor in PRESETS:
            self.model.set(route.model)
        direct_app = None if (demo or exact or target) else self._direct_launch_app(vendor, self.text())
        if demo:
            detail, info = "Offline demo   /   No API key required", "This example stays on your PC. No real input is sent."
        elif exact:
            detail = f"Local shortcut   /   {exact.label}   ·   {exact.shortcut}"
            info = "Exact match. No screenshot or model request for this shortcut."
        elif direct_app:
            detail = f"Direct OS launch   /   {direct_app[1]}"
            info = "Allowlisted local application launcher. No screenshot or model request needed."
        else:
            detail = f"{route.profile}   /   {route.model}   ·   {self.decision.get()}"
            if self.guide_only.get():
                detail += "   ·   Guide only (Tutor)"
            if target and self.mask_windows.get():
                info = f"Pixels outside the selected window are masked black ({self.display_name(target)})."
            elif target:
                info = "Even previews share the full monitor (" + self.display_name(target) + ")."
            else:
                info = "Even a preview shares the selected monitor with the model."
            if self.guide_only.get():
                info = "Guide-only (Tutor) · draws marks without clicking or typing."
            if self.decision.get() == "TypeSafe Jev":
                info += " Jev may receive text and images."
        self.privacy.set(info)
        self.route_text.set(detail)
        self._update_model_note()
        self.run.configure(
            text=tr(lang, "btn.run_demo") if demo else tr(lang, "btn.run_once") if live else tr(lang, "btn.preview"),
            style="Alert.TButton" if live else "Primary.TButton",
        )

    def _cdp_port(self) -> int:
        try:
            port = int(self.cdp_port_var.get().strip())
        except (TypeError, ValueError):
            return 9222
        return port if 1024 <= port <= 65535 else 9222

    def clear_overlay(self) -> None:
        self.overlay.clear()

    def play_swarm_demo(self) -> None:
        self.overlay.start_swarm_demo()
        self.append("3-Agent Swarm animation started on screen.\n")
        self.status.set("3-Agent Swarm")

    def submit_hud(self, text: str) -> None:
        clean = " ".join((text or "").split())
        if not clean:
            return
        if self.stop:
            if self.output.steer(clean):
                self.append(f"Steer   {clean}\n")
                self.status.set("Steered")
            else:
                self.append("Live steering is available during an active desktop task.\n")
            return
        self.set_task(clean)
        self.start("run")

    def launch_browser(self) -> None:
        port = self._cdp_port()
        try:
            msg = launch_debug_browser(port=port)
        except BrowserError as exc:
            messagebox.showerror("AI Browser", str(exc))
            return
        except OSError as exc:
            messagebox.showerror("AI Browser", f"Could not launch browser: {exc}")
            return
        self.append(msg + "\n")
        self.status.set(f"Browser :{port}")

    def refresh(self):
        vendor = self.provider()
        busy, demo = self.stop is not None, vendor == "fake"
        custom = vendor == "openai-compatible"
        codex, claude_sub = vendor == "codex", vendor == "claude-cli"
        router = vendor == "openrouter"
        jev = self.decision.get() == "TypeSafe Jev"
        profiles = profiles_for(vendor, self.router_models if router else None)
        self.profiles.configure(values=profiles)
        if self.profile.get() not in profiles:
            self.profile.set("Custom" if self.profile.get() == "Astra" else profiles[0])
        if router:
            values = self._openrouter_model_values()
        elif claude_sub:
            values = CLAUDE_CLI_MODELS
        else:
            values = PRESETS.get(vendor, [])
        self.model_box.configure(values=values)
        if router:
            self.model_filter_box.master.pack(before=self.jf_box.master, side="left", expand=True, fill="x", padx=(0, 8))
        else:
            self.model_filter_box.master.pack_forget()
        for widget in (self.check, self.login, self.account, self.cli_help, self.key_box.master, self.address_row):
            widget.pack_forget()
        if codex or claude_sub:
            self.login.configure(text="Sign in with Claude" if claude_sub else "Sign in with ChatGPT")
            self.login.pack(side="left")
            self.account.pack(side="left", padx=8)
            self.cli_help.pack(side="left")
        elif vendor not in ("fake", "ollama", "lmstudio"):
            self.key_box.master.pack(side="left", fill="x", expand=True, padx=(0, 8))
            if router:
                self.check.pack(side="right", anchor="s", padx=(0, 8))
        if custom:
            self.address_row.pack(before=self.model_note, fill="x")
        self._update_model_note()
        self.suggest_note.configure(text="Jev can suggest a shortcut from this text. Review it before running."
                                   if jev else "Matches short English or Polish requests locally. Enable Jev in Models for suggestions.")
        self.voice_field.configure(textvariable=self.key if vendor == "openai" else self.voice_key)
        self.voice_label.configure(text="OpenAI API key  ·  shared with Models" if vendor == "openai"
                                   else "OpenAI voice API key  ·  separate from ChatGPT")
        active_chat = busy and self.job.kind in CHAT
        kind = self.chat_kind()
        if not active_chat:
            self.voice_row.pack(before=self.audio_info, fill="x", pady=4)
        if kind == "realtime" and not active_chat:
            self.rt_row.pack(before=self.voice_row, fill="x", pady=4)
        else:
            self.rt_row.pack_forget()
        if kind == "gpt_live":
            self.voice_widget.configure(values=LIVE_VOICES, textvariable=self.live_voice)
            info = "GPT-Live 1.1 listens while speaking. OpenAI bills by duration. "
            info += ("Choose a vision provider in Models for optional screen tasks." if demo else
                     "Work… keeps the call open. Share screen… sends one image for description.")
        elif kind == "realtime":
            self.voice_widget.configure(values=VOICES, textvariable=self.voice)
            info = "OpenAI bills audio and transcription. Work… keeps the call open. Share screen… sends one reviewed image."
        else:
            self.voice_widget.configure(values=("Windows",), textvariable="")
            self.voice_widget.set("Windows")
            info = "Windows reads replies aloud. The mic pauses during playback. Choose your provider in Models."
        self.audio_info.configure(text=info)
        self.voice_options.pack_forget()
        self.link_openai.pack_forget()
        if active_chat:
            self.call.pack_forget()
            self.work.pack(side="left", before=self.mute)
            self.mini_dictate.pack_forget()
            self.mini_work.pack(side="left", before=self.mini_call)
            self.voice_row.pack_forget()
            self.whisper.pack_forget()
            self.voice_auto_chk.pack_forget()
            self.captions.pack(before=self.call_row, fill="x", padx=(0, 8), pady=5)
        else:
            self.work.pack_forget()
            self.call.pack(side="left", before=self.mute)
            self.mini_work.pack_forget()
            self.mini_dictate.pack(side="left", before=self.mini_call)
            self.captions.pack_forget()
            self.whisper.pack(before=self.audio_info, anchor="w", pady=2)
            self.voice_auto_chk.pack(before=self.audio_info, anchor="w", pady=2)
            self.voice_options.pack(fill="x", pady=1)
            if demo and kind == "gpt_live":
                self.link_openai.pack(side="left", padx=6)
        self.mini_note.configure(textvariable=self.caption if active_chat else self.route_text)
        lang = LANGUAGES.get(self.language_name.get(), "en")
        self.mic.configure(text=tr(lang, "btn.dictate_local" if self.local_stt.get() else "btn.dictate"))
        self.update_mode()
        # Freeze the current configuration during a job. Navigation and Stop remain available.
        def set_enabled(parent):
            for w in parent.winfo_children():
                if isinstance(w, ttk.Frame):
                    set_enabled(w)
                elif isinstance(w, (ttk.Button, ttk.Entry, ttk.Checkbutton, ttk.Menubutton, tk.Text)):
                    w.configure(state="disabled" if busy else "readonly" if isinstance(w, ttk.Combobox) else "normal")
        set_enabled(self.body)
        set_enabled(self.bar)
        if not busy:
            if not demo and (self.profile.get() == "Custom" or vendor not in PRESETS):
                self.model_box.configure(state="normal")
            if vendor not in PRESETS:
                self.profiles.configure(state="disabled")
            if not jev:
                self.jf_box.configure(state="disabled")
            if demo:
                for w in (self.task, self.control, self.deciders, self.probe, self.mic, self.mini_dictate,
                          self.workspace.recipes, self.workspace.picker):
                    w.configure(state="disabled")
            if kind == "turn":
                for w in (self.voice_widget, self.voice_display):
                    w.configure(state="disabled")
        self.share_screen.configure(state="normal" if active_chat and not self.calls.active
                                    and not self.stop.stopped and (kind == "realtime" or
                                    (kind == "gpt_live" and not demo)) else "disabled")
        self.update_request()
        for w in (self.work, self.mini_work):
            w.configure(state="normal" if active_chat and not self.calls.active and not self.stop.stopped else "disabled")
        for w in (self.cancel, self.mini_stop):
            w.configure(state="normal" if busy else "disabled")
        for w in (self.mute, self.mini_mute):
            w.configure(text="Unmute" if self.muted.is_set() else "Mute",
                        state="normal" if active_chat and not self.stop.stopped else "disabled")

    def update_request(self):
        phrase = self.last_proposal or self.last_phrase
        chat = self.job and self.job.kind in CHAT and not self.stop.stopped
        available = phrase and not self.calls.active and (not self.stop or chat)
        name = "End & review" if chat else "Use proposed task" if self.last_proposal else "Use last request"
        self.draft.configure(text=name, state="normal" if available else "disabled")
        key = exact_action(phrase) if available and chat and self.workspace.target is None else None
        for widget in (self.send_key, self.mini_key):
            if key:
                action = ACTIONS[key]
                widget.configure(text=f"{action.label}   ·   Send {action.shortcut}", state="normal")
                widget.pack(fill="x", padx=(0, 8), pady=3)
            else:
                widget.pack_forget()

    def pick_shortcut(self, key):
        self.shortcut_id = key
        for code, widget in self.tiles.items():
            widget.configure(style="Primary.TButton" if code == key else "Tile.TButton")
        item = ACTIONS[key]
        self.shortcut_text.set(f"{item.label}   /   {item.shortcut}")

    def toggle_mute(self):
        if self.muted.is_set():
            self.muted.clear()
            self.status.set("Listening")
        else:
            self.muted.set()
            self.status.set("Muted")
        self.refresh()

    def use_phrase(self):
        draft = self.last_proposal or self.last_phrase
        if draft and self.job and self.job.kind in CHAT and not self.calls.active:
            self.pending_draft = draft
            self.cancel_task()
            return
        if draft and not self.stop:
            if self.provider() == "fake" and exact_action(draft):
                self.pick_shortcut(exact_action(draft))
                self.show("Shortcuts")
            elif self.provider() == "fake":
                self.previous_task = draft
                self.show("Models")
                self.append("Choose a provider to load your voice draft.\n")
            else:
                self.set_task(draft)
                self.show("Task")

    def sign_in(self):
        from .providers import ProviderError

        vendor = self.provider()
        try:
            if vendor == "claude-cli":
                from .providers.claude_cli import launch_login as claude_login
                claude_login()
                self.append("Complete Claude sign-in in the terminal window, then select Check sign-in.\n")
            else:
                from .providers.codex import launch_login
                launch_login()
                self.append("Complete ChatGPT sign-in in the Codex window, then select Check sign-in.\n")
        except (ProviderError, OSError) as exc:
            messagebox.showerror("Subscription sign-in", str(exc))

    def check_signin(self):
        self.start("claude_status" if self.provider() == "claude-cli" else "status")

    def copy_cli_install(self):
        cmd = (
            "npm install -g @anthropic-ai/claude-code"
            if self.provider() == "claude-cli"
            else "npm install -g @openai/codex"
        )
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(cmd)
        except tk.TclError:
            pass
        self.append(f"CLI install command copied to clipboard: {cmd}\n")

    @staticmethod
    def _direct_launch_app(vendor: str, text: str):
        if vendor == "openai-compatible":
            return None
        lower = text.strip().lower()
        if not lower.startswith(("launch ", "open_app ", "start_app ", "uruchom ", "otwórz ", "otworz ", "odpal ")):
            return None
        cleaned = text.strip()
        if lower.startswith(("launch ", "open_app ", "start_app ")):
            cleaned = cleaned.split(None, 1)[1].strip(" \"'")
        return resolve_app(cleaned)

    def make_job(self, kind, apply=False, *, request=None, target=None):
        vendor = self.provider()
        text = self.text() if request is None else request
        live = bool(apply or (request is None and kind == "run" and self.live.get() and vendor != "fake"))
        if kind == "run" and (vendor != "fake" or request is not None):
            if request is None:
                target = self.workspace.target
            key = exact_action(text)
            custom = None if (target or key) else custom_shortcut_for("*", text)
            if (target and window_action(target, text)) or (target is None and (key or custom)):
                cfg = DesktopConfig("fake:demo", "", 0)
                cfg.window_target = target
                return Job("shortcut", cfg, text if (target or custom) else key, live)
            if target is None and (app_spec := self._direct_launch_app(vendor, text)):
                return Job("launch_app", DesktopConfig("fake:demo", "", 0), app_spec[0], live)
            if vendor == "fake":
                raise ValueError("Choose a model before the call for screen tasks, or try an exact shortcut.")
        if kind == "shortcut":
            return Job(kind, DesktopConfig("fake:demo", "", 0), self.shortcut_id, live)
        if kind == "suggest":
            text = self.request.get().strip()
        if kind in ("run", "team", "suggest") and not text:
            raise ValueError("Enter a task first.")
        if kind == "turn" and vendor == "fake":
            raise ValueError("Choose a provider in Models before starting selected-model chat.")
        endpoint = ""
        if vendor == "openai-compatible" and kind in ("run", "team", "probe", "turn", "vision"):
            endpoint = self.endpoint.get().strip()
            if not endpoint:
                raise ValueError("Enter the base URL in Models.")
        chosen_model = self.model.get().strip()
        prof = self.profile.get()
        if (vendor == "openrouter" and prof != "Custom" and self.router_models is not None
                and PRESETS["openrouter"][1] not in self.router_models):
            live_slug = pick_live_openrouter_model(self.router_models, "" if kind in ("turn", "vision") else text, prof)
            if live_slug:
                chosen_model = live_slug
                prof = "Custom"
        cfg = DesktopConfig(vendor + ":" + chosen_model, self.key.get().strip(), self.screens.current(),
                            decider=DECIDERS[self.decision.get()], jf_key=self.jf_key.get().strip(),
                            endpoint=endpoint, voice_key=self.voice_key.get().strip())
        for name, value in self.limits().items():
            setattr(cfg, name, value)
        cfg.windows_hints, cfg.confirm_every = self.hints.get(), self.confirm.get()
        cfg.window_mask = self.mask_windows.get()
        cfg.action_speed = self.action_speed.get().strip().lower() or "balanced"
        cfg.guide_only = self.guide_only.get()
        cfg.windows_background = self.win_bg.get()
        cfg.cdp_port = self._cdp_port()
        cfg.show_cursors = self.show_cursors.get()
        app_profile = family_for(target.exe) if target else ""
        if kind in ("run", "probe", "turn", "team", "vision"):
            route = apply_profile(cfg, "" if kind in ("turn", "vision") else text, prof,
                                  self.router_models if vendor == "openrouter" else None,
                                  app_profile=app_profile)
            if (vendor == "openrouter" and self.router_models is not None and route.model == PRESETS[vendor][-1]
                    and route.model not in self.router_models):
                raise ValueError("Astra is absent from the checked OpenRouter catalog. Select another model.")
            if not route.model or not _vendor_has_key(cfg, cfg.provider):
                raise ValueError("Check your model and provider key in Models.")
        if kind == "run":
            cfg.router_budget_usd = float(self.budget.get())
            cfg.window_target = target
            cfg.available_models = self.router_models if vendor == "openrouter" else None
        if kind in ("run", "suggest") and cfg.decider == "jf" and not cfg.api_key("typesafe"):
            raise ValueError("Add a TypeSafe Jev key or select Local rules in Models.")
        if self.local_stt.get():
            cfg.stt = "whisper:local"
        if kind in ("dictate", "turn") and cfg.stt != "whisper:local" and not _vendor_has_key(cfg, cfg.stt):
            raise ValueError("Set the transcription provider key in Models or Talk, or use local whisper.cpp.")
        if kind in ("gpt_live", "realtime") and not cfg.api_key("openai"):
            raise ValueError(f"{self.voice_mode.get()} needs an OpenAI API key. Use Talk or OPENAI_API_KEY.")
        if kind == "gpt_live":
            return Job(kind, cfg, voice=self.live_voice.get(), model=GPT_LIVE)
        return Job(kind, cfg, "demo" if kind == "run" and vendor == "fake" else text, live,
                   self.voice.get(), self.rt_model.get(), pace=self.pace.get())

    @staticmethod
    def action_for(job):
        window = getattr(job.cfg, "window_target", None)
        if window:
            return window_action(window, job.text)
        if job.text in ACTIONS:
            return ACTIONS[job.text]
        custom = custom_shortcut_for("*", job.text)
        if custom:
            return QuickAction(custom[1][0], "press " + custom[0], custom[1])
        raise KeyError(job.text)

    @staticmethod
    def consent(job):
        cfg = job.cfg
        if job.live:
            window = getattr(cfg, "window_target", None)
            name = window.label if window else "the foreground desktop"
            if job.kind == "shortcut":
                target = f"Send {Desktop.action_for(job).shortcut} to {name}?"
            elif job.kind == "launch_app":
                spec = resolve_app(job.text)
                app_name = spec[1] if spec else job.text
                target = f"Launch {app_name} on this computer?"
            elif getattr(cfg, "guide_only", False):
                target = f"Let {cfg.provider} guide you on {name} (Tutor mode — draws marks only, no clicks or typing)?"
            elif window and getattr(cfg, "window_mask", True):
                target = f"Let {cfg.provider} control {name} for this task? Pixels outside it are masked."
            else:
                target = f"Let {cfg.provider} control {name} for this task? It receives the full monitor."
            if cfg.decider == "jf":
                target += " Jev may receive task text and images. Auto may use a faster model."
            return messagebox.askyesno("Allow input once", target + "\n\nMove the mouse or press a key to interrupt.",
                                       default="no")
        prompt = None
        if job.kind == "dictate":
            prompt = f"Send one utterance to {cfg.stt} for transcription? You can review the draft first."
        elif job.kind == "turn":
            prompt = f"Use the microphone with {cfg.stt} and send transcripts to {cfg.provider} until Stop?"
        elif job.kind == "realtime":
            prompt = f"Stream your microphone to OpenAI {job.model} until Stop? Audio and transcription are billed separately."
        elif job.kind == "gpt_live":
            prompt = (f"Stream your microphone to OpenAI {job.model} until Stop? This API is billed by session "
                      "duration, including muted time. Sharing a screenshot or sending input requires a separate click.")
        elif job.kind == "probe":
            prompt = f"Send a generated color sample to {cfg.provider}? This checks vision without reading your screen."
        elif job.kind == "team" and cfg.provider != "fake:demo":
            prompt = f"Send your task to {cfg.provider} for up to three text-only planning calls?"
        return not prompt or messagebox.askokcancel("Voice-control-agent", prompt + "\nProvider charges may apply.")

    def start(self, kind="run", *, apply=False):
        if self.stop:
            return
        try:
            job = self.make_job(kind, apply)
        except ValueError as exc:
            messagebox.showerror("Check settings", str(exc))
            return
        if not self.consent(job):
            return
        self.job = job
        self.stop = KillSwitch()
        self.muted.clear()
        self.started = time.monotonic()
        self.elapsed.set("0:00")
        self.level = 0
        if kind in CHAT:
            self.last_phrase = self.last_proposal = self.pending_draft = ""
            self.caption.set("Connecting…")
        self.live.set(False)
        self.status.set("Listening" if kind in ("dictate", "mic_check") else "Running" if job.live else "Working")
        if self.background_badge.get() and kind not in ("shortcut", "check", "status"):
            if kind in (*CHAT, "dictate", "mic_check"):
                bg_ev = {"op": "bg_status", "visible": True, "mode": "voice", "label": "Listening · Agent ready", "detail": "Talk active"}
            elif kind == "team":
                bg_ev = {"op": "bg_status", "visible": True, "mode": "swarm", "label": "3 Agents · Planning", "detail": "Team swarm"}
            elif getattr(job.cfg, "guide_only", False):
                bg_ev = {"op": "bg_status", "visible": True, "mode": "tutor", "label": "Tutor · Guiding", "detail": "No clicks sent"}
            else:
                bg_ev = {"op": "bg_status", "visible": True, "mode": "agent", "label": "Agent working", "detail": "Esc×2 to stop"}
            self.overlay.apply(bg_ev)
        self.refresh()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        if job.kind in {"run", "team", "turn", "probe"}:
            self.append(f"{job.cfg.provider}  /  {job.kind}\n")
        if kind in {"run", "team"} and self.history.get() and self.provider() != "fake":
            try:
                remember_task(self.text())
                self.load_history()
            except OSError:
                self.append("Could not save task history.\n")
        worker = threading.Thread(target=job.worker, args=(self.output, self.stop, self.muted), daemon=True)
        if job.live or (job.kind == "run" and job.cfg.provider != "fake:demo"):
            self.root.iconify()
            self.root.after(40, self.launch_hidden, worker, time.monotonic() + 2)
        else:
            worker.start()

    def launch_hidden(self, worker, deadline):
        if self.stop.stopped or time.monotonic() >= deadline:
            self.output.events.put(("end", "Stopped"))
        elif self.root.winfo_viewable():
            self.root.after(30, self.launch_hidden, worker, deadline)
        else:
            self.root.after(100, worker.start)

    def append(self, text, tag=""):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _draw_header_orb(self, now: float) -> None:
        if not hasattr(self, "header_orb"):
            return
        active = self.stop is not None or self.overlay.state.has_visuals()
        kind = self.job.kind if self.job else ""
        if kind in (*CHAT, "dictate", "mic_check"):
            color = "#34d399"
        elif kind == "team" or self.status.get() == "3-Agent Swarm":
            color = VIOLET
        elif active:
            color = CYAN
        else:
            color = BLUE
        self.header_orb.itemconfigure(self.header_orb_dot, fill=color, outline=color)
        if active and not self.reduce.get():
            ring_color = color if math.sin(now * 4.5) > 0 else DARK
            self.header_orb.itemconfigure(self.header_orb_ring, outline=ring_color)
        else:
            self.header_orb.itemconfigure(self.header_orb_ring, outline=DARK)

    def animate(self):
        now = time.monotonic()
        if self.started is not None:
            seconds = int(now - self.started)
            elapsed = f"{seconds // 60}:{seconds % 60:02d}"
            if self.elapsed.get() != elapsed:
                self.elapsed.set(elapsed)
        if now - self.last_visual < .05:
            return
        self.last_visual = now
        self._draw_header_orb(now)
        if not self.compact and self.page not in ("Start", "Talk"):
            return
        if not self.root.winfo_viewable():
            return
        status = self.status.get()
        testing = self.job and self.job.kind == "mic_check"
        chat = self.job and self.job.kind in CHAT
        title = status if chat or testing else "Ready to talk"
        detail = {"gpt_live": "GPT-Live 1.1", "turn": self.vendor.get(), "realtime": self.rt_model.get()}[self.chat_kind()]
        if testing:
            detail = f"Local mic check   ·   {self.level}%"
        elif chat:
            detail += "   ·   " + self.elapsed.get()
        if self.compact:
            target = self.mini_wave
        elif self.page == "Start" and not testing:
            self.hero.update_signal("Your voice, your PC", "WINDOWS    /    LIQUID GLASS", 0, not self.reduce.get())
            return
        else:
            target = self.hero if self.page == "Start" else self.wave
        target.welcome = False if testing else target is self.hero
        target.update_signal(title, detail, 0 if self.muted.is_set() else self.level,
                             not self.reduce.get(), status == "Speaking")

    def poll(self):
        self._poll_after = None
        if self.closing and self.stop is None:
            return
        # Bound UI work per tick even when a transport flushes many deltas.
        for _ in range(100):
            if self.output.events.empty():
                break
            kind, value = self.output.events.get()
            if kind == "end":
                if self.stop:
                    self.stop.trigger("Session ended")
                self.calls.reset()
                self.started = None
                self.level = 0
                self.hero.welcome = True
                self.stop = self.job = None
                if self.closing:
                    if self.hotkeys is not None:
                        self.hotkeys.stop()
                    for fn in (self.hud.close, self.overlay.destroy, self.root.quit, self.root.destroy):
                        try:
                            fn()
                        except tk.TclError:
                            pass
                    return
                self.overlay.apply({"op": "clear_preview"})
                self.overlay.apply({"op": "clear_cursors"})
                self.overlay.apply({"op": "bg_status", "visible": False})
                self.status.set(value)
                if self.elapsed.get() == "0:00":
                    self.elapsed.set("")
                self.refresh()
                self.root.deiconify()
                if self.pending_draft:
                    self.last_phrase, self.last_proposal = self.pending_draft, ""
                    self.pending_draft = ""
                    self.use_phrase()
            elif kind == "overlay":
                self.overlay.apply(value)
            elif kind == "local_ai":
                if value:
                    provider_name, model_id = value
                    self.vendor.set(provider_name)
                    self.select()
                    if model_id:
                        self.model.set(model_id)
                    self.status.set(f"{provider_name} ready")
                    self.append(f"Detected local server: {provider_name}" + (f" ({model_id})" if model_id else "") + ".\n")
                else:
                    self.status.set("Ready")
                    self.append("No local Ollama (:11434) or LM Studio (:1234) server responded.\n")
                self.refresh_readiness()
            elif kind == "usage":
                model, in_tok, out_tok, cost = value
                self.usage.record(model=model, input_tokens=in_tok, output_tokens=out_tok, reported_usd=cost)
                self.usage_text.set(self.usage.summary())
            elif kind == "hotkey":
                if value == "dictate" and not self.stop and self.provider() != "fake":
                    self.root.deiconify()
                    self.root.lift()
                    self.start("dictate")
                elif value == "mute" and self.job and self.job.kind in CHAT and self.stop and not self.stop.stopped:
                    self.toggle_mute()
                elif value == "mini":
                    self.root.deiconify()
                    self.toggle_mini()
                    self.root.lift()
            elif kind in ("snapshot", "side_done"):
                self.calls.receive(kind, *value)
            elif kind == "level":
                self.level = int(value)
            elif kind == "caption":
                self.caption.set(value[-126:] or "Listening…")
            elif kind == "partial_user":
                self.caption.set(value[-126:])
            elif kind == "shared":
                self.append(value + "\n")
            elif kind == "new_turn":
                self.last_proposal = self.last_phrase = ""
                self.caption.set("Listening…")
                self.update_request()
            elif kind == "state":
                if self.stop and not self.stop.stopped:
                    self.status.set("Muted" if self.muted.is_set() else value)
                    if value == "Listening" and self.caption.get() == "Connecting…":
                        self.caption.set("Listening…")
            elif kind == "models":
                self.router_models = value
                current = self.model.get().removeprefix("openrouter:")
                best = pick_live_openrouter_model(value, self.text(), self.profile.get())
                if current not in value and best:
                    self.profile.set("Custom")
                    self.model.set(best)
                    self.append(f"Selected latest OpenRouter vision model: {best}.\n")
                elif current not in value:
                    self.append("This model is absent from the catalog. Use Custom to select another.\n")
                self._refresh_model_values()
            elif kind == "draft":
                if self.compact:
                    self.toggle_mini()
                self.set_task(value)
                self.show("Task")
                if self.voice_auto_run.get() and self.provider() != "fake":
                    self.root.after(90, self._run_voice_draft)
            elif kind == "shortcut":
                self.pick_shortcut(value)
                self.append(f"Suggested {ACTIONS[value].label}. Nothing was sent.\n")
            elif kind == "log":
                self.append(value)
            else:
                if kind == "proposal":
                    self.last_proposal = value
                elif kind == "user":
                    if self.job and self.job.kind == "turn":
                        self.last_proposal = ""
                    self.last_phrase = value
                if kind in ("proposal", "user", "assistant"):
                    self.caption.set(" ".join(value.split())[-126:])
                    self.update_request()
                self.append(kind.title() + "   ", kind)
                self.append(value + "\n")
        if self.closing and self.stop is None:
            return
        try:
            self._poll_pointer_spotlight()
            self.animate()
            interval = 28 if self.stop else 34 if self.cursor_spotlight.get() and not self.reduce.get() else 66 if self.page == "Start" and not self.reduce.get() else 110
            self._poll_after = self.root.after(interval, self.poll)
        except tk.TclError:
            self._poll_after = None

    def _run_voice_draft(self) -> None:
        if not self.closing and self.stop is None and self.text():
            self.start("run")

    def apply_pointer_spotlight(self) -> None:
        if self.closing:
            return
        if not self.cursor_spotlight.get():
            self._prev_pointer = None
            self._prev_pressed = False
            self.overlay.apply({"op": "pointer", "visible": False})
        else:
            self._poll_pointer_spotlight()

    def _poll_pointer_spotlight(self) -> None:
        if self.closing or not self.cursor_spotlight.get():
            return
        try:
            if not self.root.winfo_exists() or not self.root.winfo_viewable():
                return
            x, y = capture_displays.cursor_position()
        except Exception:
            try:
                x, y = self.root.winfo_pointerxy()
            except Exception:
                return
        pressed = False
        if sys.platform == "win32":
            try:
                user32 = C.WinDLL("user32")
                pressed = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
            except Exception:
                pressed = False
        pos = (int(x), int(y))
        click = pressed and not self._prev_pressed
        if pos != self._prev_pointer or pressed != self._prev_pressed or not self.overlay.state.spotlight.visible:
            self._prev_pointer = pos
            self._prev_pressed = pressed
            self.overlay.apply({"op": "pointer", "visible": True, "x": pos[0], "y": pos[1], "pressed": pressed, "click": click})

    def cancel_task(self):
        if self.stop:
            self.stop.trigger("Stop")
            self.job.work.cancel("Stop")
            self.status.set("Stopping")
            self.calls.reset()
            self.refresh()

    def close(self):
        self.closing = True
        if self.stop:
            self.cancel_task()
        else:
            for attr in ("_poll_after", "_auto_check_after"):
                tid = getattr(self, attr, None)
                if tid is not None:
                    try:
                        self.root.after_cancel(tid)
                    except tk.TclError:
                        pass
                    setattr(self, attr, None)
            if self.hotkeys is not None:
                self.hotkeys.stop()
            for fn in (self.hud.close, self.overlay.destroy, self.root.quit, self.root.destroy):
                try:
                    fn()
                except tk.TclError:
                    pass


def main():
    if sys.platform == "win32":
        from .capture.windows import ensure_dpi_awareness
        ensure_dpi_awareness()
    root = tk.Tk()
    Desktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
