"""Windows desk. All Tk access stays on this thread, including permission prompts."""
from __future__ import annotations

import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from PIL import Image, ImageTk

from .audio.conversation import MODELS as REALTIME_MODELS, VOICES
from .cli import _vendor_has_key
from .config import split_spec
from .connections import DECIDERS, DesktopConfig
from .desktop_jobs import Job, Output
from .preferences import Preferences, clear_history, load_preferences, recent_tasks, remember_task, save_preferences
from .quick_actions import ACTIONS, exact_action
from .routing import PRESETS, PROFILES, PROVIDERS, apply_profile, select_model
from .safety import KillSwitch

INK, BLUE, MUTED, BG, LINE = "#132544", "#2256cc", "#485c79", "#f4f7fc", "#c5d1e5"
DARK, CYAN, RED = "#10213b", "#60ebdd", "#ae2342"
DEMO = "Move the pointer, click and type a greeting in a simulation."
TABS = ("Task", "Shortcuts", "Talk", "Models", "Controls")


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


def style_window(root):
    root.configure(background=BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 10), foreground=INK, background=BG)
    style.configure("Note.TLabel", font=("Segoe UI", 9), foreground=MUTED)
    style.configure("TEntry", padding=6, bordercolor=LINE)
    style.configure("TCombobox", padding=6, bordercolor=LINE)
    style.map("TCombobox", fieldbackground=[("readonly", "white")])
    style.configure("TButton", background="#e1e9f6", padding=(11, 8), borderwidth=0)
    style.map("TButton", background=[("active", "#d4e1f8")])
    for name, bg, active, fg in (("Primary.", BLUE, "#1741ac", "white"), ("Alert.", RED, "#8f1a36", "white"),
                                 ("Tile.", "white", "#dfedff", INK)):
        style.configure(name + "TButton", background=bg, foreground=fg, font=("Segoe UI", 10, "bold"))
        style.map(name + "TButton", background=[("disabled", "#d8e1ee"), ("active", active)],
                  foreground=[("disabled", "#616f87")])
    style.configure("TCheckbutton", padding=4)
    style.map("TCheckbutton", background=[("active", "#e8effb")])


class Desktop:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Voice-control-agent  •  Windows")
        root.protocol("WM_DELETE_WINDOW", self.close)
        style_window(root)
        with Image.open(Path(__file__).with_name("agent.ico")) as icon:
            self.icon = ImageTk.PhotoImage(icon.resize((42, 42)))
        root.iconphoto(True, self.icon)
        self.output, self.muted = Output(), threading.Event()
        self.stop = self.job = None
        self.router_models = None
        self.closing = self.compact = False
        self.previous_task = ""
        self.last_phrase = self.last_proposal = ""
        self.shortcut_id = "explorer"
        self.page = ""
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
        self.local_stt = tk.BooleanVar(value=p.local_stt)
        self.voice = tk.StringVar(value=p.voice)
        self.rt_model = tk.StringVar(value=p.realtime_model)
        self.voice_mode = tk.StringVar(value=p.voice_mode)
        self.budget = tk.StringVar(value="0")
        self.values = {name: tk.StringVar(value=str(getattr(p, name))) for name in
                       ("max_turns", "max_seconds", "max_edge", "fps")}
        self.display = tk.StringVar()
        self.route_text, self.shortcut_text, self.privacy = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self._header()
        self.body = ttk.Frame(root, padding=(18, 6, 10, 0))
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        self.pages = {name: ttk.Frame(self.body) for name in TABS}
        for pane in self.pages.values():
            pane.grid(row=0, column=0, sticky="nsew")
        self._task()
        self._shortcuts()
        self._talk()
        self._models()
        self._controls()
        self._activity()
        self._mini()
        self.screens.current(min(p.display, len(self.screens["values"]) - 1))
        self.show("Task")
        self.select(initial=True)
        self.pick_shortcut("explorer")
        self.root.attributes("-topmost", self.pin.get())
        self.append("Start with Run demo or connect a provider in Models.\n")
        self.root.after(50, self.poll)

    def _header(self):
        header = self.header = tk.Frame(self.root, bg=DARK, padx=16, pady=10)
        header.pack(fill="x")
        tk.Label(header, image=self.icon, bg=DARK).pack(side="left")
        tk.Label(header, text="Voice-control-agent", font=("Segoe UI", 15, "bold"), fg="white",
                 bg=DARK).pack(side="left", padx=8)
        self.fold = tk.Button(header, text="Mini", command=self.toggle_mini, bg="#243c60", fg="white",
                              activebackground=BLUE, activeforeground="white", relief="flat", bd=0, padx=10, pady=4)
        self.fold.pack(side="right")
        tk.Label(header, textvariable=self.status, font=("Segoe UI", 9, "bold"),
                 fg=CYAN, bg=DARK).pack(side="right", padx=10)
        self.nav = tk.Frame(self.root, bg="white")
        self.nav.pack(fill="x")
        self.tabs = {}
        for name in TABS:
            tab = tk.Button(self.nav, text=name, command=lambda n=name: self.show(n), relief="flat",
                            bg="white", bd=0, highlightthickness=0, padx=12, pady=10, cursor="hand2",
                            activebackground="#dae8ff", activeforeground=BLUE, font=("Segoe UI", 10, "bold"))
            tab.pack(side="left", expand=True, fill="x")
            self.tabs[name] = tab

    def _task(self):
        page = self.pages["Task"]
        r = row(page)
        self.choices = field(r, "Provider", self.vendor, PROVIDERS, 18)
        self.choices.bind("<<ComboboxSelected>>", self.select)
        self.screens = field(r, "Display", self.display, self.screen_names(), 18)
        self.mic = button(r, "Dictate", lambda: self.start("dictate"))
        self.mic.pack(side="right", anchor="s", padx=(0, 8))
        r = row(page, 3)
        label(r, "What should I do?").pack(side="left")
        self.recent = combo(r, tk.StringVar(), [], 21)
        self.recent.bind("<<ComboboxSelected>>", lambda _: self.set_task(self.recent.get()))
        self.load_history()
        self.task = tk.Text(page, height=3, width=49, font=("Segoe UI", 12), wrap="word", padx=12, pady=8,
                            relief="flat", highlightthickness=1, highlightbackground=LINE, foreground=INK,
                            highlightcolor=BLUE, undo=True)
        self.task.pack(fill="both", expand=True, padx=(0, 8), pady=(2, 5))
        self.task.bind("<<Modified>>", self.task_changed)
        label(page, textvariable=self.route_text, foreground=BLUE, wraplength=538).pack(anchor="w", pady=3)
        label(page, textvariable=self.privacy, mini=True, wraplength=530).pack(anchor="w")
        r = row(page, 9)
        self.control = ttk.Checkbutton(r, text="Allow input once", variable=self.live, command=self.update_mode)
        self.control.pack(side="left")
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
            b.grid(row=i // 3, column=i % 3, sticky="ew", padx=(0, 8), pady=4)
            tiles.columnconfigure(i % 3, weight=1, uniform="actions")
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
        r = row(page)
        self.mode_choice = field(r, "Conversation", self.voice_mode, ["OpenAI Realtime", "Selected model"], 17)
        self.mode_choice.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.rt_widget = field(r, "Realtime model", self.rt_model, REALTIME_MODELS, 21)
        self.voice_widget = field(r, "Voice", self.voice, VOICES, 10)
        self.voice_field = field(row(page), "", self.voice_key, secret=True)
        self.voice_label = self.voice_field.master.winfo_children()[0]
        self.whisper = ttk.Checkbutton(page, text="Use local whisper.cpp for dictation and selected-model chat",
                                       variable=self.local_stt, command=self.refresh)
        self.whisper.pack(anchor="w", pady=5)
        self.audio_info = label(page, mini=True, wraplength=520)
        self.audio_info.pack(anchor="w", pady=6)
        r = row(page, 10)
        self.call = button(r, "Start conversation", lambda: self.start(self.chat_kind()), "Primary.")
        self.call.pack(side="left")
        self.mute = button(r, "Mute", self.toggle_mute)
        self.mute.pack(side="left", padx=8)
        self.draft = button(r, "Use last request", self.use_phrase)
        self.draft.pack(side="right", padx=(0, 8))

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
        self.model_box = field(r, "Model ID  ·  choose Custom to edit", self.model, values=[], width=30)
        self.model_box.bind("<<ComboboxSelected>>", self.model_changed)
        self.model_box.bind("<KeyRelease>", self.model_changed)
        self.jf_box = field(r, "TypeSafe Jev key", self.jf_key, width=16, secret=True)
        self.key_row = row(page)
        self.key_box = field(self.key_row, "Provider API key  ·  session only", self.key, secret=True)
        self.check = button(self.key_row, "Check API", lambda: self.start("check"))
        self.login = button(self.key_row, "Sign in with ChatGPT", self.sign_in)
        self.account = button(self.key_row, "Check sign-in", lambda: self.start("status"))
        self.address_row = ttk.Frame(page)
        self.address = field(self.address_row, "Trusted API base URL  ·  e.g. http://localhost:8000/v1", self.endpoint, width=36)
        self.model_note = label(page, mini=True, wraplength=540)
        self.model_note.pack(anchor="w", pady=6)
        r = row(page)
        self.probe = button(r, "Test vision", lambda: self.start("probe"))
        self.probe.pack(side="left")
        button(r, "Save settings", self.save, "Primary.").pack(side="right", padx=(0, 8))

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
        field(r, "Max image edge (px)", self.values["max_edge"], (768, 1024, 1280, 1600, 1920), 15)
        field(r, "OpenRouter planner stop ($, 0 = off)", self.budget, ("0", "0.01", "0.05", "0.10", "0.50", "1"), 24)
        label(page, "Stops before the next call based on reported usage. A single call can exceed the amount.",
              mini=True, wraplength=520).pack(anchor="w", pady=3)
        for title, var in (("Ask before every pointer or keyboard action", self.confirm),
                           ("Use native Windows control positions when available", self.hints),
                           ("Keep this panel on top", self.pin),
                           ("Remember up to 12 recent tasks on this PC", self.history)):
            ttk.Checkbutton(page, text=title, variable=var,
                            command=self.apply_pin if var is self.pin else None).pack(anchor="w")
        r = row(page)
        button(r, "Clear history", self.clear).pack(side="left")
        button(r, "Save settings", self.save, "Primary.").pack(side="right", padx=8)

    def _activity(self):
        self.footer = ttk.Frame(self.root, padding=(18, 0, 18, 15))
        self.footer.pack(fill="x")
        r = row(self.footer)
        label(r, "Activity", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.cancel = button(r, "Stop", self.cancel_task, "Alert.")
        self.cancel.pack(side="right")
        label(r, "Esc twice stops desktop actions", mini=True).pack(side="right", padx=10)
        self.log = ScrolledText(self.footer, font=("Consolas", 9), width=60, height=6, wrap="word", relief="flat",
                                padx=10, pady=9, bg=DARK, fg="#dbeaff", state="disabled")
        self.log.pack(fill="both", expand=True)
        for role, color in {"Browser": "#80d2ff", "Office": "#63efb3", "Research": "#cfaeff",
                            "Developer": "#ffce72", "Supervisor": "#ff819e", "assistant": CYAN,
                            "user": "#d7ccff", "error": "#ffa9b8"}.items():
            self.log.tag_configure(role, foreground=color)

    def _mini(self):
        self.bar = ttk.Frame(self.root, padding=12)
        label(self.bar, textvariable=self.route_text, mini=True, wraplength=430).pack(anchor="w")
        r = row(self.bar)
        self.mini_dictate = button(r, "Dictate", lambda: self.start("dictate"))
        self.mini_dictate.pack(side="left")
        self.mini_call = button(r, "Talk", lambda: self.start(self.chat_kind()))
        self.mini_call.pack(side="left", padx=5)
        self.mini_mute = button(r, "Mute", self.toggle_mute)
        self.mini_mute.pack(side="left")
        self.mini_stop = button(r, "Stop", self.cancel_task, "Alert.")
        self.mini_stop.pack(side="right")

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
        self.page = name
        for tab, b in self.tabs.items():
            b.configure(fg=BLUE if name == tab else MUTED, bg="#e4eeff" if name == tab else "white")
        self.pages[name].tkraise()

    def toggle_mini(self):
        self.compact = not self.compact
        if self.compact:
            for widget in (self.nav, self.body, self.footer):
                widget.pack_forget()
            self.bar.pack(fill="x")
        else:
            self.bar.pack_forget()
            self.nav.pack(fill="x")
            self.body.pack(fill="both", expand=True)
            self.footer.pack(fill="x")
        self.fold.configure(text="Expand" if self.compact else "Mini")
        self.root.geometry("")
        self.apply_pin()

    def apply_pin(self):
        self.root.attributes("-topmost", self.compact or self.pin.get())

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
        p = Preferences(provider=self.vendor.get(), model=self.model.get().strip(), profile=self.profile.get(),
                        decider=DECIDERS[self.decision.get()], display=self.screens.current(),
                        voice=self.voice.get(), realtime_model=self.rt_model.get(), hints=self.hints.get(),
                        voice_mode=self.voice_mode.get(), local_stt=self.local_stt.get(),
                        confirm_every=self.confirm.get(), always_on_top=self.pin.get(),
                        remember_history=self.history.get(), **self.limits())
        try:
            save_preferences(p)
        except OSError:
            self.append("Cannot save preferences. Check your profile folder.\n")
            return
        self.prefs = p
        self.load_history()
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
            self.profile.set("Auto")
            self.model.set(default)
            self.decision.set("Local rules")
        if vendor == "fake":
            if self.text() != DEMO:
                self.previous_task = self.text()
            self.set_task(DEMO)
        elif self.text() == DEMO:
            self.set_task(self.previous_task)
        self.live.set(False)
        self.refresh()

    def model_changed(self, event):
        self.live.set(False)
        self.update_mode()

    def chat_kind(self):
        return "realtime" if self.voice_mode.get() == "OpenAI Realtime" else "turn"

    def update_mode(self):
        vendor = self.provider()
        demo = vendor == "fake"
        live = self.live.get()
        exact = exact_action(self.text()) if not demo else None
        route = select_model(vendor, self.text(), self.profile.get(), self.model.get())
        if self.profile.get() != "Custom" and vendor in PRESETS:
            self.model.set(route.model)
        if demo:
            detail, info = "Offline demo   /   No API key required", "This example stays on your PC. No real input is sent."
        elif exact:
            detail = f"Local shortcut   /   {ACTIONS[exact].label}   ·   {ACTIONS[exact].shortcut}"
            info = "Exact match. No screenshot or model request for this shortcut."
        else:
            detail = f"{route.profile}   /   {route.model}   ·   {self.decision.get()}"
            info = "Even a preview shares the selected monitor with the model."
            if self.decision.get() == "TypeSafe Jev":
                info += " Jev may receive screenshots too."
        self.privacy.set(info)
        self.route_text.set(detail)
        self.run.configure(text="Run demo" if demo else "Run once" if live else "Preview plan",
                           style="Alert.TButton" if live else "Primary.TButton")

    def refresh(self):
        vendor = self.provider()
        busy, demo = self.stop is not None, vendor == "fake"
        custom, codex, router = vendor == "openai-compatible", vendor == "codex", vendor == "openrouter"
        jev = self.decision.get() == "TypeSafe Jev"
        if vendor not in PRESETS:
            self.profile.set("Custom")
        self.model_box.configure(values=(self.router_models or []) if router else PRESETS.get(vendor, []))
        for widget in (self.check, self.login, self.account, self.key_box.master, self.address_row):
            widget.pack_forget()
        if codex:
            self.login.pack(side="left")
            self.account.pack(side="left", padx=8)
        elif vendor not in ("fake", "ollama", "lmstudio"):
            self.key_box.master.pack(side="left", fill="x", expand=True, padx=(0, 8))
            if router:
                self.check.pack(side="right", anchor="s", padx=(0, 8))
        if custom:
            self.address_row.pack(before=self.model_note, fill="x")
        notes = {
            "codex": "Requires the official Codex CLI and an eligible ChatGPT plan. Voice API usage is billed separately.",
            "ollama": "Start Ollama locally and enter the name of an installed vision model.",
            "lmstudio": "Start the local server in LM Studio and enter the loaded vision model ID.",
            "fake": "Pick a provider for your own tasks. Shortcuts work offline with no key.",
            "openrouter": "Check API verifies the key and lists vision models without sending a screenshot.",
            "openai-compatible": "Use a trusted Chat Completions server. Remote servers require HTTPS.",
        }
        note = notes.get(vendor, "Choose Auto for task-based routing, or Custom to enter a vision model ID.")
        if jev:
            note += " Jev checks may send screenshots to TypeSafe."
        self.model_note.configure(text=note)
        self.suggest_note.configure(text="Jev can suggest a shortcut from this text. Review it before running."
                                   if jev else "Matches short English or Polish requests locally. Enable Jev in Models for suggestions.")
        self.voice_label.configure(text=(
            "OpenAI voice key  ·  uses the OpenAI key from Models or OPENAI_API_KEY"
            if vendor == "openai" else "OpenAI voice key  ·  optional if set in the environment"
        ))
        self.audio_info.configure(text=(
            "Realtime uses an OpenAI API key and bills audio and transcription separately. You can interrupt by speaking."
            if self.chat_kind() == "realtime" else
            "Your model replies through Windows speech. The microphone pauses during playback. Select a provider in Models."
        ) + " No screen access or automatic actions. Use headphones.")
        self.mic.configure(text="Dictate locally" if self.local_stt.get() else "Dictate")
        self.update_mode()
        # Freeze the current configuration during a job. Navigation and Stop remain available.
        def set_enabled(parent):
            for w in parent.winfo_children():
                if isinstance(w, ttk.Frame):
                    set_enabled(w)
                elif isinstance(w, (ttk.Button, ttk.Entry, ttk.Checkbutton, tk.Text)):
                    w.configure(state="disabled" if busy else "readonly" if isinstance(w, ttk.Combobox) else "normal")
        set_enabled(self.body)
        set_enabled(self.bar)
        if not busy:
            if not demo and self.profile.get() == "Custom":
                self.model_box.configure(state="normal")
            if vendor not in PRESETS:
                self.profiles.configure(state="disabled")
            if not jev:
                self.jf_box.configure(state="disabled")
            if demo:
                for w in (self.task, self.control, self.deciders, self.probe, self.mic, self.mini_dictate):
                    w.configure(state="disabled")
            if vendor == "openai":
                self.voice_field.configure(state="disabled")
            if self.chat_kind() == "turn":
                for w in (self.voice_widget, self.rt_widget):
                    w.configure(state="disabled")
        self.draft.configure(text="Use proposed task" if self.last_proposal else "Use last request",
                             state="normal" if (self.last_proposal or self.last_phrase) and not busy else "disabled")
        for w in (self.cancel, self.mini_stop):
            w.configure(state="normal" if busy else "disabled")
        for w in (self.mute, self.mini_mute):
            w.configure(text="Unmute" if self.muted.is_set() else "Mute",
                        state="normal" if busy and self.job.kind in ("turn", "realtime") else "disabled")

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
        if draft and not self.stop:
            if self.provider() == "fake":
                self.previous_task = draft
                self.show("Models")
                self.append("Choose a provider to load your voice draft.\n")
            else:
                self.set_task(draft)
                self.show("Task")

    def sign_in(self):
        from .providers.codex import launch_login
        from .providers import ProviderError

        try:
            launch_login()
            self.append("Complete ChatGPT sign-in in the Codex window, then select Check sign-in.\n")
        except (ProviderError, OSError) as exc:
            messagebox.showerror("Codex sign-in", str(exc))

    def make_job(self, kind, apply=False):
        vendor = self.provider()
        text = self.text()
        live = bool(apply or (kind == "run" and self.live.get() and vendor != "fake"))
        if kind == "run" and vendor != "fake" and exact_action(text):
            self.pick_shortcut(exact_action(text))
            kind = "shortcut"
        if kind == "shortcut":
            return Job(kind, DesktopConfig("fake:demo", "", 0), self.shortcut_id, live)
        if kind == "suggest":
            text = self.request.get().strip()
        if kind in ("run", "team", "suggest") and not text:
            raise ValueError("Enter a task first.")
        if kind == "turn" and vendor == "fake":
            raise ValueError("Choose a provider in Models before starting selected-model chat.")
        endpoint = ""
        if vendor == "openai-compatible" and kind in ("run", "team", "probe", "turn"):
            endpoint = self.endpoint.get().strip()
            if not endpoint:
                raise ValueError("Enter the base URL in Models.")
        cfg = DesktopConfig(vendor + ":" + self.model.get().strip(), self.key.get().strip(), self.screens.current(),
                            decider=DECIDERS[self.decision.get()], jf_key=self.jf_key.get().strip(),
                            endpoint=endpoint, voice_key=self.voice_key.get().strip())
        for name, value in self.limits().items():
            setattr(cfg, name, value)
        cfg.windows_hints, cfg.confirm_every = self.hints.get(), self.confirm.get()
        if kind in ("run", "probe", "turn", "team"):
            route = apply_profile(cfg, "" if kind == "turn" else text, self.profile.get(),
                                  self.router_models if vendor == "openrouter" else None)
            if not route.model or not _vendor_has_key(cfg, cfg.provider):
                raise ValueError("Check your model and provider key in Models.")
        if kind == "run":
            cfg.router_budget_usd = float(self.budget.get())
        if kind in ("run", "suggest") and cfg.decider == "jf" and not cfg.api_key("typesafe"):
            raise ValueError("Add a TypeSafe Jev key or select Local rules in Models.")
        if self.local_stt.get():
            cfg.stt = "whisper:local"
        if kind in ("dictate", "turn") and cfg.stt != "whisper:local" and not _vendor_has_key(cfg, cfg.stt):
            raise ValueError("Set the transcription provider key in Models or Talk, or use local whisper.cpp.")
        if kind == "realtime" and not cfg.api_key("openai"):
            tab = "Models" if vendor == "openai" else "Talk"
            raise ValueError(f"OpenAI Realtime needs an OpenAI API key. Use {tab} or OPENAI_API_KEY.")
        return Job(kind, cfg, "demo" if kind == "run" and vendor == "fake" else text, live,
                   self.voice.get(), self.rt_model.get())

    @staticmethod
    def consent(job):
        cfg = job.cfg
        if job.live:
            target = (f"Send {ACTIONS[job.text].shortcut} to the foreground desktop?" if job.kind == "shortcut" else
                      f"Let {cfg.provider} control the foreground desktop for this task? It receives the selected screen.")
            return messagebox.askyesno("Allow input once", target + "\n\nMove the mouse or press a key to interrupt.",
                                       default="no")
        prompt = None
        if job.kind == "dictate":
            prompt = f"Send one utterance to {cfg.stt} for transcription? You can review the draft first."
        elif job.kind == "turn":
            prompt = f"Use the microphone with {cfg.stt} and send transcripts to {cfg.provider} until Stop?"
        elif job.kind == "realtime":
            prompt = f"Stream your microphone to OpenAI {job.model} until Stop? Audio and transcription are billed separately."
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
        self.live.set(False)
        self.status.set("Listening" if kind == "dictate" else "Running" if job.live else "Working")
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
        if kind in ("realtime", "turn"):
            self.last_phrase = self.last_proposal = ""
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

    def poll(self):
        while not self.output.events.empty():
            kind, value = self.output.events.get()
            if kind == "end":
                self.stop = self.job = None
                if self.closing:
                    self.root.destroy()
                    return
                self.status.set(value)
                self.refresh()
                self.root.deiconify()
            elif kind == "state":
                self.status.set("Muted" if self.muted.is_set() else value)
            elif kind == "models":
                self.router_models = value
                if self.model.get().removeprefix("openrouter:") not in value:
                    self.append("This model is absent from the catalog. Use Custom to select another.\n")
            elif kind == "draft":
                if self.compact:
                    self.toggle_mini()
                self.set_task(value)
                self.show("Task")
            elif kind == "shortcut":
                self.pick_shortcut(value)
                self.append(f"Suggested {ACTIONS[value].label}. Nothing was sent.\n")
            elif kind == "log":
                self.append(value)
            else:
                if kind == "proposal":
                    self.last_proposal = value
                elif kind == "user":
                    self.last_phrase = value
                self.append(kind.title() + "   ", kind)
                self.append(value + "\n")
        self.root.after(50, self.poll)

    def cancel_task(self):
        if self.stop:
            self.stop.trigger("Stop")
            self.status.set("Stopping")

    def close(self):
        if self.stop:
            self.closing = True
            self.cancel_task()
        else:
            self.root.destroy()


def main():
    if sys.platform == "win32":
        from .capture.windows import ensure_dpi_awareness
        ensure_dpi_awareness()
    root = tk.Tk()
    Desktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
