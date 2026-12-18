"""Window targeting and editable desktop recipes shared by Task and Talk."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .app_profiles import SHORTCUTS, TEMPLATES, family_for
from .window_target import list_targets


class Workspace(ttk.Frame):
    def __init__(self, parent, changed, load, target=None, on_manage=None):
        super().__init__(parent)
        self.target = target
        self._changed = changed
        self._load = load
        self._on_manage = on_manage
        self._targets = {}
        self.picker = ttk.Combobox(self, width=24, state="readonly", postcommand=self._refresh)
        self.picker.set(target.label if target else "Any app · foreground")
        self.picker.bind("<<ComboboxSelected>>", self._select)
        self.picker.pack(side="left", fill="x", expand=True)
        self.recipes = ttk.Menubutton(self, text="Workflows")
        self.recipes.pack(side="right", padx=(8, 0))
        self.menu = tk.Menu(
            self.recipes, tearoff=False, postcommand=self._recipes,
            bg="#0f1b30", fg="#f1f6ff", activebackground="#182b49", activeforeground="#2dd4bf",
            bd=0, relief="flat",
        )
        self.recipes.configure(menu=self.menu)

    def _refresh(self):
        self._targets = {"Any app · foreground": None}
        self._targets.update({t.label: t for t in list_targets()})
        self.picker.configure(values=list(self._targets))

    def _select(self, _event):
        # Only a user selection can change the target. Keep a closed window
        # pinned until explicitly replaced, so a stale choice fails closed.
        value = self.picker.get()
        if value in self._targets:
            self.target = self._targets[value]
            self._changed()

    def _recipes(self):
        from .custom_profiles import custom_shortcuts_for, custom_templates_for, load_custom_profiles

        self.menu.delete(0, "end")
        for child in self.menu.winfo_children():
            child.destroy()
        family = family_for(self.target.exe) if self.target else None
        for name, templates in TEMPLATES.items():
            if family and name not in (family, "General"):
                continue
            submenu = tk.Menu(
                self.menu, tearoff=False, bg="#0f1b30", fg="#f1f6ff",
                activebackground="#182b49", activeforeground="#2dd4bf", bd=0, relief="flat",
            )
            for label, draft in templates.items():
                if not family and name != "General":
                    draft = f"In {name if name != 'Browser' else 'the browser'}, use the current window. " + draft
                submenu.add_command(label=label, command=lambda text=draft: self._load(text))
            self.menu.add_cascade(label=name, menu=submenu)
        if family and SHORTCUTS[family]:
            self.menu.add_separator()
            for key, phrases in SHORTCUTS[family].items():
                self.menu.add_command(label=phrases[0], accelerator=key.title(),
                                      command=lambda phrase=phrases[0]: self._load(phrase))
        exe = self.target.exe if self.target else "*"
        custom_tpl = custom_templates_for(exe)
        custom_sc = custom_shortcuts_for(exe)
        if not self.target:
            # Also surface per-app custom submenus when browsing in foreground mode.
            all_custom = load_custom_profiles()
            for c_exe, entry in all_custom.items():
                if c_exe == "*":
                    continue
                tpls = entry.get("templates") or {}
                if tpls:
                    sub = tk.Menu(
                        self.menu, tearoff=False, bg="#0f1b30", fg="#f1f6ff",
                        activebackground="#182b49", activeforeground="#2dd4bf", bd=0, relief="flat",
                    )
                    for label, draft in tpls.items():
                        sub.add_command(label=label, command=lambda text=draft: self._load(text))
                    self.menu.add_cascade(label=f"{entry.get('name', c_exe)} (custom)", menu=sub)
        if custom_tpl or custom_sc:
            self.menu.add_separator()
            for label, draft in custom_tpl.items():
                self.menu.add_command(label=f"★ {label}", command=lambda text=draft: self._load(text))
            for chord, phrases in custom_sc.items():
                self.menu.add_command(label=f"★ {phrases[0]}", accelerator=chord.title(),
                                      command=lambda phrase=phrases[0]: self._load(phrase))
        if self._on_manage is not None:
            self.menu.add_separator()
            self.menu.add_command(label="Manage custom workflows…", command=self._on_manage)


def review_work(controls, voice):
    desk = controls.desk
    panel = controls.review = tk.Toplevel(desk.root)
    panel.title("Work during a call")
    panel.configure(bg="#080f1d")
    panel.transient(desk.root)
    body = ttk.Frame(panel, padding=18)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="Work during a call", font=("Segoe UI", 15, "bold")).pack(anchor="w")
    ttk.Label(body, text="Choose a window or keep the foreground desktop.", style="Note.TLabel").pack(
        anchor="w", pady=(2, 10))

    def load(text):
        editor.delete("1.0", "end")
        editor.insert("1.0", text)
        editor.focus_set()

    def refresh(*_):
        editor.edit_modified(False)
        try:
            task = prepare(False)
            if task.kind == "shortcut":
                action = desk.action_for(task)
                text = f"Local shortcut   /   {action.label}   ·   {action.shortcut}\nNo screenshot or planner call."
            else:
                text = (f"{task.cfg.provider}   /   {desk.decision.get()}\n"
                        f"Preview and Run share a full monitor ({desk.display_name(workspace.target)}).")
                if task.cfg.decider == "jf":
                    text += " Jev may receive task text and images."
            enabled = "normal"
        except ValueError as exc:
            text, enabled = str(exc), "disabled"
        note.configure(text=text)
        preview.configure(state=enabled)
        run.configure(state=enabled)

    def prepare(live):
        return desk.make_job("run", live, request=editor.get("1.0", "end-1c").strip(), target=workspace.target)

    workspace = Workspace(body, refresh, load, desk.workspace.target)
    workspace.pack(fill="x")
    editor = tk.Text(body, height=5, width=50, font=("Segoe UI", 12), wrap="word",
                     padx=12, pady=10, relief="flat", undo=True,
                     bg="#101d32", fg="#eef5ff", insertbackground="#60ebdd",
                     highlightthickness=1, highlightbackground="#294469", highlightcolor="#38bdf8")
    editor.pack(fill="both", expand=True, pady=10)
    note = ttk.Label(body, wraplength=455, justify="left", foreground="#60ebdd")
    note.pack(anchor="w")
    ttk.Label(body, style="Note.TLabel", wraplength=440, justify="left", text=(
        "The call continues while the panel is hidden. Move the mouse or press a key to interrupt live work. "
        "You can also say “stop working” when your mic is on. Voice recognition can lag."
    )).pack(anchor="w", pady=(12, 16))
    buttons = ttk.Frame(body)
    buttons.pack(fill="x")

    def finish(live=None):
        if panel is not controls.review:
            return
        if live is None:
            controls.reset()
            desk.refresh()
            return
        try:
            task = prepare(live)
        except ValueError as exc:
            messagebox.showerror("Check settings", str(exc), parent=panel)
            return
        if not desk.consent(task) or not controls.current(voice) or panel is not controls.review:
            return
        if not voice.work.reserve():
            return
        controls.review = None
        panel.destroy()
        stop, output = desk.stop, desk.output
        desk.append(f"During call   /   {task.cfg.provider if task.kind == 'run' else 'Local shortcut'}\n")
        controls._hide(voice, lambda: voice.work.run(voice, task, output, stop), "side_done")

    ttk.Button(buttons, text="Cancel", command=finish).pack(side="left")
    run = ttk.Button(buttons, text="Run once", style="Alert.TButton", command=lambda: finish(True))
    run.pack(side="right")
    preview = ttk.Button(buttons, text="Preview", style="Primary.TButton", command=lambda: finish(False))
    preview.pack(side="right", padx=8)
    panel.protocol("WM_DELETE_WINDOW", finish)
    panel.bind("<Escape>", lambda _: finish())
    editor.bind("<<Modified>>", lambda _: refresh() if editor.edit_modified() else None)
    # Snapshot the request once. New speech while editing cannot change consent.
    load(desk.last_proposal or desk.last_phrase or (desk.text() if desk.provider() != "fake" else ""))
    refresh()
    panel.grab_set()
